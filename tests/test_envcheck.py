"""Verify envcheck.py — 文件状态、配置启用、运行状态三条轴独立。

不碰真实 models/LLM/：所有路径都指向 tempfile 临时目录，模型文件用几字节
伪造文件代替（只判前 4 字节魔数与体积阈值，不需要真权重）。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_envcheck.py
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根
failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


import types

pkg = types.ModuleType("cdpack")
pkg.__path__ = [PKG]
sys.modules["cdpack"] = pkg

for name in ("comfy_client", "recaption", "envcheck"):
    spec = importlib.util.spec_from_file_location(f"cdpack.{name}",
                                                 os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"cdpack.{name}"] = mod
    setattr(pkg, name, mod)
    spec.loader.exec_module(mod)

ec = sys.modules["cdpack.envcheck"]
cc = sys.modules["cdpack.comfy_client"]
rc = sys.modules["cdpack.recaption"]


def by_id(report, item_id):
    for g in report["groups"]:
        for it in g["items"]:
            if it["id"] == item_id:
                return it
    return None


def write_gguf(path, size, magic=b"GGUF"):
    """造一个只有头 4 字节有意义的假 gguf。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(magic)
        f.write(b"\0" * max(0, size - 4))


tmp = tempfile.mkdtemp(prefix="cd_envcheck_")
real_min = dict(ec.MIN_BYTES)
ec.MIN_BYTES.update({"localmt": 100, "torii": 100, "mmproj": 100})

env_backup = {k: os.environ.get(k) for k in ("RECAPTION_MODEL", "RECAPTION_MMPROJ")}
for k in env_backup:
    os.environ.pop(k, None)


def run(*, model, template="", mt=True, recap=True, mt_status=None,
        recap_running=False, wash_running=False):
    return ec.run_check(localmt_model=model, template_path=template,
                        localmt_enabled=mt, local_recaption_enabled=recap,
                        localmt_status=mt_status,
                        local_recaption_running=recap_running,
                        wash_running=wash_running)


try:
    print("1. 结构与全绿汇总")
    good_model = os.path.join(tmp, "models", "good.gguf")
    write_gguf(good_model, 4096)
    os.environ["RECAPTION_MODEL"] = good_model
    os.environ["RECAPTION_MMPROJ"] = good_model

    rep = run(model=good_model)
    check("有 groups", len(rep["groups"]) == 2, str(rep["groups"]))
    check("三条模型 + 一条模板", sum(len(g["items"]) for g in rep["groups"]) == 4)
    check("summary.total 是全部条目", rep["summary"]["total"] == 4, str(rep["summary"]))
    check("全绿 healthy=true", rep["summary"]["healthy"] is True)
    check("启用四项", rep["summary"]["enabled"] == 4)
    check("不再有 unused 状态", "unused" not in rep["summary"])
    check("内置模板通过", by_id(rep, "wash_template")["status"] == "ok")
    check("每条都有 enabled 与 runtime", all(
        "enabled" in it and isinstance(it["runtime"], dict)
        for g in rep["groups"] for it in g["items"]))

    print("\n2. 坏路径逐项隔离")
    rep = run(model="\0bad\0path")
    check("坏路径不抛异常", isinstance(rep, dict))
    check("坏路径那项是 fail", by_id(rep, "localmt_model")["status"] == "fail")
    check("其余项仍有结论", by_id(rep, "wash_template")["status"] == "ok")
    check("失败计入汇总", rep["summary"]["fail"] == 1, str(rep["summary"]))

    print("\n3. 模型文件四态")
    missing = os.path.join(tmp, "models", "nope.gguf")
    not_gguf = os.path.join(tmp, "models", "fake.gguf")
    write_gguf(not_gguf, 4096, magic=b"PK\x03\x04")
    tiny = os.path.join(tmp, "models", "tiny.gguf")
    write_gguf(tiny, 20)
    ok_file = os.path.join(tmp, "models", "ok.gguf")
    write_gguf(ok_file, 4096)

    for label, path, want in (("缺失", missing, "fail"),
                              ("非 GGUF", not_gguf, "fail"),
                              ("偏小", tiny, "warn"),
                              ("正常", ok_file, "ok")):
        rep = run(model=path)
        it = by_id(rep, "localmt_model")
        check(f"{label} -> {want}", it["status"] == want, str(it))
        if want != "ok":
            check(f"{label} 带 fix", bool(it["fix"]), str(it))
            check(f"{label} 带 path", it["path"] == path, str(it))

    print("\n4. 文件状态与配置启用独立")
    rep = run(model=missing, mt=False, recap=False)
    check("停用项文件缺失仍是 fail", by_id(rep, "localmt_model")["status"] == "fail")
    check("但 enabled=false", by_id(rep, "localmt_model")["enabled"] is False)
    check("结论明确当前配置未启用", "当前配置未启用" in by_id(rep, "localmt_model")["detail"])
    check("停用失败项不给修复指引", not by_id(rep, "localmt_model")["fix"])
    check("三个模型停用", rep["summary"]["disabled"] == 3, str(rep["summary"]))
    check("只统计启用的模板", rep["summary"]["fail"] == 0 and rep["summary"]["ok"] == 1,
          str(rep["summary"]))
    check("停用项不影响 healthy", rep["summary"]["healthy"] is True)

    rep_on = run(model=missing, mt=True, recap=False)
    check("启用同一个缺失文件 -> fail", by_id(rep_on, "localmt_model")["status"] == "fail")
    check("启用后计入汇总", rep_on["summary"]["fail"] == 1)
    check("启用项有修复指引", bool(by_id(rep_on, "localmt_model")["fix"]))

    rep = run(model=ok_file, mt=False, recap=False)
    check("停用但文件正常仍报 ok", by_id(rep, "localmt_model")["status"] == "ok")
    check("仍带体积事实", "MB" in by_id(rep, "localmt_model")["detail"])
    check("带当前配置未启用", "当前配置未启用" in by_id(rep, "localmt_model")["detail"])

    print("\n5. 本地翻译运行状态")
    rep = run(model=ok_file, mt_status={"loaded": True, "unload_in_seconds": 32.4})
    runtime = by_id(rep, "recaption_model")["runtime"]
    check("已加载状态", by_id(rep, "localmt_model")["runtime"]["state"] == "loaded")
    check("显示卸载倒计时", "32 秒后卸载" in by_id(rep, "localmt_model")["runtime"]["label"],
          str(by_id(rep, "localmt_model")["runtime"]))
    rep = run(model=ok_file, mt_status={"loaded": False, "unload_in_seconds": None})
    check("卸载后按需运行", by_id(rep, "localmt_model")["runtime"]["state"] == "on_demand")
    check("按需运行不显示未使用", "未使用" not in by_id(rep, "localmt_model")["runtime"]["label"])
    rep = run(model=ok_file, mt=False, mt_status={"loaded": True, "unload_in_seconds": 10})
    check("配置停用仍显示真实驻留进程",
          by_id(rep, "localmt_model")["runtime"]["state"] == "loaded"
          and "10 秒后卸载" in by_id(rep, "localmt_model")["runtime"]["label"])
    rep = run(model=ok_file, mt_status={"loaded": None, "busy": True,
                                        "unload_in_seconds": None})
    check("轻量状态锁忙时不阻塞",
          by_id(rep, "localmt_model")["runtime"]["state"] == "running"
          and by_id(rep, "localmt_model")["runtime"]["label"] == "加载或翻译中")
    rep = run(model=ok_file, mt_status={"loaded": True})
    check("没有倒计时也只说已加载", by_id(rep, "localmt_model")["runtime"]["label"] == "已加载")
    check("运行状态不影响文件状态", by_id(rep, "localmt_model")["status"] == "ok")
    check("运行状态不影响汇总", rep["summary"]["healthy"] is True)

    print("\n6. 重新描述与工作流运行状态分别归属")
    rep = run(model=ok_file, recap=True, recap_running=True)
    check("本地重新描述运行中", by_id(rep, "recaption_model")["runtime"]["state"] == "running")
    check("mmproj 同步运行中", by_id(rep, "recaption_mmproj")["runtime"]["state"] == "running")
    check("重新描述不冒充工作流运行", by_id(rep, "wash_template")["runtime"]["state"] == "on_demand")
    check("运行中不影响汇总", rep["summary"]["healthy"] is True)
    rep = run(model=ok_file, recap=False, recap_running=True)
    check("本地任务运行中不因配置切换而隐藏",
          by_id(rep, "recaption_model")["runtime"]["state"] == "running"
          and by_id(rep, "recaption_model")["enabled"] is False)
    check("本地重新描述不点亮工作流", by_id(rep, "wash_template")["runtime"]["state"] == "on_demand")
    rep = run(model=ok_file, recap=True, wash_running=True)
    check("工作流运行不点亮重新描述模型", by_id(rep, "recaption_model")["runtime"]["state"] == "on_demand")
    check("工作流运行中", by_id(rep, "wash_template")["runtime"]["state"] == "running")
    rep = run(model=ok_file, recap=False, wash_running=False)
    check("后端停用仍按需运行", by_id(rep, "recaption_model")["runtime"]["state"] == "on_demand")
    check("工作流按需运行", by_id(rep, "wash_template")["runtime"]["state"] == "on_demand")

    print("\n7. 工作流模板四态")
    rep = run(model=ok_file)
    check("内置模板通过", by_id(rep, "wash_template")["status"] == "ok")
    check("内置模板 path 指向真实文件",
          by_id(rep, "wash_template")["path"] == cc.BUILTIN_TEMPLATE)

    gone = os.path.join(tmp, "gone.api.json")
    it = by_id(run(model=ok_file, template=gone), "wash_template")
    check("自定义缺失 -> fail", it["status"] == "fail")
    check("缺失 fix 说不存在", "不存在" in it["fix"], it["fix"][:80])
    check("修复指引不重复完整路径", gone not in it["fix"], it["fix"][:120])

    ui_tpl = os.path.join(tmp, "ui.json")
    with open(ui_tpl, "w", encoding="utf-8") as f:
        json.dump({"nodes": [{"id": 1, "type": "LoadImage"}], "links": []}, f)
    it = by_id(run(model=ok_file, template=ui_tpl), "wash_template")
    check("画布存档 -> fail", it["status"] == "fail")
    check("提示 Export (API)", "Export (API)" in it["fix"])

    no_out = os.path.join(tmp, "noout.json")
    with open(no_out, "w", encoding="utf-8") as f:
        json.dump({"1": {"class_type": "LoadImage", "inputs": {"image": "x.png"}}}, f)
    it = by_id(run(model=ok_file, template=no_out), "wash_template")
    check("缺输出节点 -> fail", it["status"] == "fail")
    check("fix 指出缺哪类节点", "输出" in it["fix"] or "保存" in it["fix"])

    dup = os.path.join(tmp, "dup.json")
    with open(dup, "w", encoding="utf-8") as f:
        json.dump({
            "1": {"class_type": "LoadImage", "inputs": {"image": "x.png"}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
            "3": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        }, f)
    it = by_id(run(model=ok_file, template=dup), "wash_template")
    check("同类节点重复 -> fail", it["status"] == "fail")
    check("fix 列出候选 id", "#2" in it["fix"] and "#3" in it["fix"])

    print("\n8. 检查只读")
    before = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns)
              for p in (ok_file, ui_tpl, cc.BUILTIN_TEMPLATE)}
    for _ in range(3):
        run(model=ok_file, template=ui_tpl,
            mt_status={"loaded": True, "unload_in_seconds": 10})
    after = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns) for p in before}
    check("反复检查后文件大小与 mtime 不变", before == after, str(before))

    print("\n9. 体积阈值与格式")
    check("localmt 阈值 >= 1 GiB", real_min["localmt"] >= (1 << 30))
    check("torii 阈值 >= 256 MiB", real_min["torii"] >= (256 << 20))
    check("mmproj 阈值 >= 64 MiB", real_min["mmproj"] >= (64 << 20))
    check("本地翻译模型阈值最大", real_min["localmt"] > real_min["torii"])
    check("GB 档", ec._human_size(4 * (1 << 30)) == "4.0 GB")
    check("MB 档", ec._human_size(600 << 20) == "600 MB")

    print("\n10. 图像相似度环境与模型")
    ec.MIN_BYTES["similarity_model"] = 100
    sim_venv = os.path.join(tmp, "sim_venv")
    sim_py = os.path.join(sim_venv, "Scripts", "python.exe")
    sim_site = os.path.join(sim_venv, "Lib", "site-packages")
    os.makedirs(sim_site)
    os.makedirs(os.path.dirname(sim_py), exist_ok=True)
    with open(sim_py, "wb") as f:
        f.write(b"")
    os.makedirs(os.path.join(sim_site, "transformers-5.11.0.dist-info"))
    os.makedirs(os.path.join(sim_site, "torch-2.10.0.dist-info"))
    sim_model = os.path.join(tmp, "sim_model")
    os.makedirs(sim_model)
    with open(os.path.join(sim_model, "config.json"), "w") as f:
        f.write("{}")
    with open(os.path.join(sim_model, "model.safetensors"), "wb") as f:
        f.write(b"x" * 500)

    def sim_snap(py=sim_py, model=sim_model, worker=None, build_running=False):
        return {"python": py, "model": model, "worker": worker,
                "build_running": build_running,
                "transformers_required": "5.11.0"}

    def run_sim(snap, mt=False, recap=False):
        return ec.run_check(
            localmt_model=ok_file, template_path="",
            localmt_enabled=mt, local_recaption_enabled=recap,
            localmt_status=None, local_recaption_running=False,
            wash_running=False, similarity_status=snap)

    rep = run_sim(sim_snap())
    check("相似度分组出现", any(g.get("id") == "similarity" for g in rep["groups"]))
    env_item = by_id(rep, "similarity_env")
    model_item = by_id(rep, "similarity_model")
    check("运行环境 ok 且报版本", env_item["status"] == "ok"
          and "5.11.0" in env_item["detail"], str(env_item))
    check("模型 ok 且报权重文件数", model_item["status"] == "ok"
          and "1 个权重文件" in model_item["detail"], str(model_item))
    check("相似度两项计入汇总", rep["summary"]["total"] == 6
          and rep["summary"]["enabled"] == 3 and rep["summary"]["disabled"] == 3,
          str(rep["summary"]))
    check("全绿 healthy", rep["summary"]["healthy"] is True)

    rep = run_sim(sim_snap(py=os.path.join(tmp, "no_sim_python.exe")))
    it = by_id(rep, "similarity_env")
    check("解释器缺失 -> fail", it["status"] == "fail", str(it))
    check("解释器缺失 fix 指向安装脚本",
          "setup_similarity_env.ps1" in it["fix"], it["fix"])
    check("解释器缺失带路径", it["path"] == os.path.join(tmp, "no_sim_python.exe"))

    # transformers 版本不对
    bad_site = os.path.join(tmp, "sim_venv_bad", "Scripts", "python.exe")
    bad_sp = os.path.join(tmp, "sim_venv_bad", "Lib", "site-packages")
    os.makedirs(bad_sp)
    os.makedirs(os.path.dirname(bad_site), exist_ok=True)
    with open(bad_site, "wb") as f:
        f.write(b"")
    os.makedirs(os.path.join(bad_sp, "transformers-5.3.0.dist-info"))
    os.makedirs(os.path.join(bad_sp, "torch-2.10.0.dist-info"))
    rep = run_sim(sim_snap(py=bad_site))
    it = by_id(rep, "similarity_env")
    check("transformers 版本不符 -> fail", it["status"] == "fail"
          and "5.11.0" in it["detail"] and "5.3.0" in it["detail"], str(it))

    # 缺 torch
    no_torch_site = os.path.join(tmp, "sim_venv_notorch", "Scripts", "python.exe")
    no_torch_sp = os.path.join(tmp, "sim_venv_notorch", "Lib", "site-packages")
    os.makedirs(no_torch_sp)
    os.makedirs(os.path.dirname(no_torch_site), exist_ok=True)
    with open(no_torch_site, "wb") as f:
        f.write(b"")
    os.makedirs(os.path.join(no_torch_sp, "transformers-5.11.0.dist-info"))
    rep = run_sim(sim_snap(py=no_torch_site))
    it = by_id(rep, "similarity_env")
    check("缺 torch -> fail", it["status"] == "fail" and "torch" in it["detail"], str(it))

    # 非 venv 解释器（没有 site-packages）→ warn
    bare_py = os.path.join(tmp, "bare", "python.exe")
    os.makedirs(os.path.dirname(bare_py))
    with open(bare_py, "wb") as f:
        f.write(b"")
    rep = run_sim(sim_snap(py=bare_py))
    it = by_id(rep, "similarity_env")
    check("非 venv 解释器 -> warn", it["status"] == "warn", str(it))

    # 模型目录四态
    rep = run_sim(sim_snap(model=os.path.join(tmp, "no_sim_model")))
    it = by_id(rep, "similarity_model")
    check("模型目录缺失 -> fail", it["status"] == "fail", str(it))
    no_cfg = os.path.join(tmp, "sim_model_nocfg")
    os.makedirs(no_cfg)
    with open(os.path.join(no_cfg, "model.safetensors"), "wb") as f:
        f.write(b"x" * 500)
    it = by_id(run_sim(sim_snap(model=no_cfg)), "similarity_model")
    check("缺 config.json -> fail", it["status"] == "fail"
          and "config.json" in it["detail"], str(it))
    no_w = os.path.join(tmp, "sim_model_now")
    os.makedirs(no_w)
    with open(os.path.join(no_w, "config.json"), "w") as f:
        f.write("{}")
    it = by_id(run_sim(sim_snap(model=no_w)), "similarity_model")
    check("没有 safetensors -> fail", it["status"] == "fail", str(it))
    tiny_dir = os.path.join(tmp, "sim_model_tiny")
    os.makedirs(tiny_dir)
    with open(os.path.join(tiny_dir, "config.json"), "w") as f:
        f.write("{}")
    with open(os.path.join(tiny_dir, "model.safetensors"), "wb") as f:
        f.write(b"x" * 10)
    it = by_id(run_sim(sim_snap(model=tiny_dir)), "similarity_model")
    check("权重过小 -> warn", it["status"] == "warn", str(it))

    # 运行状态快照：已加载倒计时 / 构建中
    rep = run_sim(sim_snap(worker={"loaded": True, "unload_in_seconds": 42.0}))
    it = by_id(rep, "similarity_model")
    check("worker 已加载状态", it["runtime"]["state"] == "loaded"
          and "42 秒后卸载" in it["runtime"]["label"], str(it["runtime"]))
    rep = run_sim(sim_snap(worker={"loaded": False}, build_running=True))
    it = by_id(rep, "similarity_model")
    check("构建中状态", it["runtime"]["state"] == "running"
          and "构建" in it["runtime"]["label"], str(it["runtime"]))
    check("运行状态不影响汇总", rep["summary"]["healthy"] is True)

    print("\n11. 相似度检查只读")
    before = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns)
              for p in (sim_py, os.path.join(sim_model, "config.json"),
                        os.path.join(sim_model, "model.safetensors"))}
    for _ in range(3):
        run_sim(sim_snap(worker={"loaded": True, "unload_in_seconds": 10}))
    after = {p: (os.path.getsize(p), os.stat(p).st_mtime_ns) for p in before}
    check("反复检查不改解释器与模型文件", before == after, str(before))

finally:
    for k, v in env_backup.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    ec.MIN_BYTES.clear()
    ec.MIN_BYTES.update(real_min)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
