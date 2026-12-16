"""图像相似度模块测试：索引增量、余弦分数、重复组聚类、worker 子进程协议。

不打外网、不需要 torch/真模型：向量用确定性的假函数生成，worker 用临时假脚本
走同一套 stdin/stdout 行协议。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_similarity.py
"""

import importlib.util
import json
import math
import os
import py_compile
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, PKG)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


spec = importlib.util.spec_from_file_location(
    "similarity", os.path.join(PKG, "similarity.py"))
similarity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(similarity)

tmp = tempfile.mkdtemp(prefix="cd_similarity_")

try:
    print("1. 语法与基础工具")
    py_compile.compile(os.path.join(PKG, "similarity_worker.py"), doraise=True)
    check("similarity_worker.py 语法可编译", True)

    root = os.path.join(tmp, "dataset")
    os.makedirs(root)
    for name in ("10.png", "2.png", "1.jpg", "note.txt"):
        with open(os.path.join(root, name), "wb") as f:
            f.write(b"x" * (10 + len(name)))
    os.makedirs(os.path.join(root, "sub.png"))
    images = similarity.scan_images(root, {".png", ".jpg"})
    check("只收图片扩展名", set(images) == {"1", "2", "10"}, str(list(images)))
    check("顺序按 (len(stem), stem) 与 _pair 一致",
          list(images) == ["1", "2", "10"], str(list(images)))
    check("记录 mtime_ns 与 size",
          all("mtime_ns" in v and "size" in v and "path" in v
              for v in images.values()))

    p1 = similarity.index_path(tmp, root)
    p2 = similarity.index_path(tmp, root.upper() if os.name == "nt" else root)
    check("index_path 按规范路径哈希且落在 runtime 下",
          p1 == p2 and os.path.dirname(os.path.dirname(p1)) == tmp
          and p1.endswith(".npz"), p1)

    print("\n2. 索引读写与状态")
    meta = {"model": "test/model", "dim": 4, "preprocess": "v1"}
    vecs = {
        "1": [1.0, 0.0, 0.0, 0.0],
        "2": [0.9, 0.43588989, 0.0, 0.0],
        "10": [0.0, 1.0, 0.0, 0.0],
    }
    calls = []

    def embed_one(path):
        stem = os.path.splitext(os.path.basename(path))[0]
        calls.append(stem)
        return vecs[stem]

    data = similarity.build_index(images, None, embed_one, **meta)
    check("首次构建嵌入全部图片", calls == ["1", "2", "10"], str(calls))
    check("向量已 L2 归一化",
          all(abs(math.sqrt(sum(x * x for x in row)) - 1.0) < 1e-5
              for row in data["vectors"].tolist()))
    check("stems 顺序沿用 images",
          data["stems"] == ["1", "2", "10"], str(data["stems"]))
    check("mtimes/sizes 与图片一致",
          [int(x) for x in data["mtimes"]] == [images[s]["mtime_ns"] for s in data["stems"]]
          and [int(x) for x in data["sizes"]] == [images[s]["size"] for s in data["stems"]])

    similarity.save_index(p1, data)
    loaded = similarity.load_index(p1)
    check("保存后可读回", loaded is not None and loaded["stems"] == data["stems"])
    check("元信息往返一致",
          loaded["model"] == "test/model" and loaded["dim"] == 4
          and loaded["preprocess"] == "v1")

    st = similarity.index_status(loaded, images, **meta)
    check("刚构建完为 ready", st["state"] == "ready" and st["count"] == 3, str(st))

    st = similarity.index_status(None, images, **meta)
    check("无索引为 missing 且 missing=图片数",
          st["state"] == "missing" and st["missing"] == 3, str(st))

    bad_meta = dict(meta, model="other/model")
    st = similarity.index_status(loaded, images, **bad_meta)
    check("换模型 -> stale/model_changed",
          st["state"] == "stale" and st["reason"] == "model_changed", str(st))
    bad_pre = dict(meta, preprocess="v2")
    st = similarity.index_status(loaded, images, **bad_pre)
    check("换预处理 -> stale/preprocess_changed",
          st["state"] == "stale" and st["reason"] == "preprocess_changed", str(st))

    # 改动一张（内容长度变化 → size/mtime 变化）
    with open(os.path.join(root, "2.png"), "ab") as f:
        f.write(b"changed")
    images2 = similarity.scan_images(root, {".png", ".jpg"})
    st = similarity.index_status(loaded, images2, **meta)
    check("改一张 -> stale/images_changed 且 changed=1",
          st["state"] == "stale" and st["changed"] == 1
          and st["missing"] == 0 and st["removed"] == 0, str(st))

    # 删一张
    os.remove(os.path.join(root, "10.png"))
    images3 = similarity.scan_images(root, {".png", ".jpg"})
    st = similarity.index_status(loaded, images3, **meta)
    check("删一张 -> removed=1 且 changed=1",
          st["state"] == "stale" and st["removed"] == 1
          and st["changed"] == 1, str(st))

    print("\n3. 增量构建")
    reusable, todo = similarity.plan_build(images3, loaded, **meta)
    check("可复用未变的 1", reusable == {"1": 0}, str(reusable))
    check("只需重算改动的 2", todo == ["2"], str(todo))
    check("强制重建全部重算",
          similarity.plan_build(images3, loaded, force=True, **meta)[1]
          == ["1", "2"])
    calls.clear()
    progress = []

    def embed_one2(path):
        stem = os.path.splitext(os.path.basename(path))[0]
        calls.append(stem)
        return [0.0, 0.0, 1.0, 0.0] if stem == "2" else vecs[stem]

    data2 = similarity.build_index(
        images3, loaded, embed_one2, on_progress=lambda d, t, s: progress.append((d, t, s)), **meta)
    check("增量只嵌入变化的图", calls == ["2"], str(calls))
    check("进度回调 done/total/stem",
          progress == [(1, 1, "2")], str(progress))
    check("剔除已删除的 10", data2["stems"] == ["1", "2"], str(data2["stems"]))
    check("未变图片的旧向量原样复用",
          [round(float(x), 3) for x in data2["vectors"][0]] == [1.0, 0.0, 0.0, 0.0])
    check("变化图片用新向量",
          [round(float(x), 3) for x in data2["vectors"][1]] == [0.0, 0.0, 1.0, 0.0])

    # 只有删除、没有新增/改动：不调用嵌入函数
    os.remove(os.path.join(root, "1.jpg"))
    images4 = similarity.scan_images(root, {".png", ".jpg"})
    check("再删一张后只剩 2", set(images4) == {"2"}, str(list(images4)))
    calls.clear()
    data3 = similarity.build_index(images4, data2, lambda p: calls.append(p), **meta)
    check("仅剔除行时不调用嵌入函数", calls == [], str(calls))
    check("仅剔除后 stems 正确", data3["stems"] == ["2"], str(data3["stems"]))

    # 元信息不符 -> 全量重算
    calls.clear()
    similarity.build_index(images3, loaded, lambda p: calls.append(p) or [1, 0, 0, 0],
                           **bad_meta)
    check("换模型后全量重算", len(calls) == 2, str(calls))

    # 维度不符的向量要报错
    try:
        similarity.build_index(images3, None, lambda p: [1.0, 0.0], **meta)
        check("维度不符报错", False, "没有抛异常")
    except similarity.SimilarityError as e:
        check("维度不符报错", "2 维" in str(e), str(e))

    try:
        similarity.build_index(images3, None, lambda p: [0.0, 0.0, 0.0, 0.0], **meta)
        check("零向量报错", False, "没有抛异常")
    except similarity.SimilarityError as e:
        check("零向量报错", "无效向量" in str(e), str(e))

    print("\n4. 损坏索引当作缺失")
    corrupt = os.path.join(tmp, "corrupt.npz")
    with open(corrupt, "wb") as f:
        f.write(b"not a zip file")
    check("损坏索引 load_index 返回 None", similarity.load_index(corrupt) is None)
    check("缺失索引 load_index 返回 None",
          similarity.load_index(os.path.join(tmp, "nope.npz")) is None)

    print("\n5. 余弦分数")
    idx = similarity.build_index(images3, None, embed_one2, **meta)
    scores = similarity.scores_for(idx, "1")
    check("参照图自己为 1.0", scores["1"] == 1.0, str(scores))
    check("正交向量余弦为 0", scores["2"] == 0.0, str(scores))
    try:
        similarity.scores_for(idx, "nope")
        check("未知参照图报错", False)
    except similarity.SimilarityError as e:
        check("未知参照图报错", "nope" in str(e), str(e))

    # 已知角度的余弦：A·B = 0.6 → 0.6
    import numpy as np
    idx2 = {
        "stems": ["a", "b", "c"],
        "vectors": np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.6, 0.8, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ], dtype=np.float32),
        "mtimes": np.zeros(3, dtype=np.int64),
        "sizes": np.zeros(3, dtype=np.int64),
        "model": "m", "dim": 4, "preprocess": "p",
    }
    sc = similarity.scores_for(idx2, "a")
    check("余弦保留四位小数", sc == {"a": 1.0, "b": 0.6, "c": 0.0}, str(sc))

    print("\n6. 单链接重复组")
    # 构造链：a-b 0.95, b-c 0.95, c-d 0.93（阈值 0.92 下都在链上，但两两并非都直连）
    def unit(angle):
        return np.array([math.cos(angle), math.sin(angle), 0.0, 0.0], dtype=np.float32)
    ang_ab = math.acos(0.95)
    ang_bc = math.acos(0.95)
    ang_cd = math.acos(0.93)
    angles = [0.0, ang_ab, ang_ab + ang_bc, ang_ab + ang_bc + ang_cd, math.pi]
    group_idx = {
        "stems": ["a", "b", "c", "d", "e"],
        "vectors": np.array([unit(t) for t in angles], dtype=np.float32),
        "mtimes": np.zeros(5, dtype=np.int64),
        "sizes": np.zeros(5, dtype=np.int64),
        "model": "m", "dim": 4, "preprocess": "p",
    }
    groups = similarity.find_groups(group_idx, 0.92)
    check("单链接把链式相连的 4 张归成一组",
          len(groups) == 1 and groups[0]["stems"] == ["a", "b", "c", "d"],
          str(groups))
    check("代表是组内第一个（编号序）",
          groups[0]["representative"] == "a", str(groups[0]))
    gscores = groups[0]["scores"]
    check("成员分数是组内最大相似度",
          abs(gscores["a"] - 0.95) < 1e-3 and abs(gscores["d"] - 0.93) < 1e-3,
          str(gscores))
    groups_hi = similarity.find_groups(group_idx, 0.96)
    check("提高阈值后无组", groups_hi == [], str(groups_hi))
    # 阈值恰好等于相似度时算同组（>=）
    groups_eq = similarity.find_groups(group_idx, 0.95 - 1e-6)
    check("阈值边界包含在内", len(groups_eq) == 1, str(groups_eq))

    # 两个组按规模降序
    v6 = np.array([
        [1.0, 0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0, 0.0],   # 0、1 一组
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],   # 2、3、4 一组（3 张）
        [0.0, 0.0, 1.0, 0.0],   # 单独
    ], dtype=np.float32)
    idx6 = {
        "stems": ["01", "02", "03", "04", "05", "06"], "vectors": v6,
        "mtimes": np.zeros(6, dtype=np.int64), "sizes": np.zeros(6, dtype=np.int64),
        "model": "m", "dim": 4, "preprocess": "p",
    }
    g6 = similarity.find_groups(idx6, 0.99)
    check("两组按规模降序",
          [g["size"] for g in g6] == [3, 2]
          and g6[0]["stems"] == ["03", "04", "05"], str(g6))
    check("单张不返回",
          similarity.find_groups(
              {"stems": ["x"], "vectors": np.array([[1.0, 0, 0, 0]], np.float32),
               "mtimes": np.zeros(1, np.int64), "sizes": np.zeros(1, np.int64),
               "model": "m", "dim": 4, "preprocess": "p"}, 0.5) == [])

    print("\n7. model_dir_ready")
    model_dir = os.path.join(tmp, "model")
    os.makedirs(model_dir)
    check("空目录不算就绪", not similarity.model_dir_ready(model_dir))
    with open(os.path.join(model_dir, "config.json"), "w") as f:
        f.write("{}")
    check("只有 config.json 不算就绪", not similarity.model_dir_ready(model_dir))
    with open(os.path.join(model_dir, "model.safetensors"), "wb") as f:
        f.write(b"weights")
    check("config + safetensors 就绪", similarity.model_dir_ready(model_dir))
    check("不存在的目录不就绪",
          not similarity.model_dir_ready(os.path.join(tmp, "nope")))

    print("\n8. 子进程协议与生命周期（假 worker）")
    fake_worker = os.path.join(tmp, "fake_worker.py")
    with open(fake_worker, "w", encoding="utf-8") as f:
        f.write(
            "import argparse, json, os, sys\n"
            "ap = argparse.ArgumentParser()\n"
            "ap.add_argument('--model')\n"
            "ap.add_argument('--idle-timeout', type=float, default=120.0)\n"
            "a = ap.parse_args()\n"
            "if not os.path.isdir(a.model):\n"
            "    print(json.dumps({'id':0,'ok':False,'ready':False,'error':'no model dir'}), flush=True)\n"
            "    sys.exit(2)\n"
            "print(json.dumps({'id':0,'ok':True,'ready':True,'dim':2}), flush=True)\n"
            "for line in sys.stdin:\n"
            "    line=line.strip()\n"
            "    if not line: continue\n"
            "    req=json.loads(line)\n"
            "    op=req.get('op') or 'embed'\n"
            "    if op=='exit':\n"
            "        print(json.dumps({'id':req.get('id'),'ok':True}), flush=True); break\n"
            "    if op=='embed':\n"
            "        p=req.get('path') or ''\n"
            "        if not os.path.isfile(p):\n"
            "            print(json.dumps({'id':req.get('id'),'ok':False,'error':'missing image'}), flush=True)\n"
            "        else:\n"
            "            print(json.dumps({'id':req.get('id'),'ok':True,'vector':[0.0,1.0]}), flush=True)\n"
            "    else:\n"
            "        print(json.dumps({'id':req.get('id'),'ok':False,'error':'unknown op'}), flush=True)\n"
        )

    sim = similarity.ImageSimilarity(sys.executable, model_dir, idle_timeout=30.0)
    sim._worker_script = lambda: fake_worker
    check("尚未调用时未加载", sim.loaded is False)
    vec = sim.embed_image(os.path.join(root, "2.png"))
    check("假 worker 返回向量", vec == [0.0, 1.0], str(vec))
    check("调用后变为已加载", sim.loaded is True)
    qs = sim.quick_status()
    check("quick_status 报告已加载与倒计时",
          qs["loaded"] is True and 0 <= qs["unload_in_seconds"] <= 30.0, str(qs))
    try:
        sim.embed_image(os.path.join(root, "no_such.png"))
        check("worker 错误透传", False)
    except similarity.SimilarityError as e:
        check("worker 错误透传", "missing image" in str(e), str(e))
    sim.unload()
    check("unload 后不再加载", sim.loaded is False)

    sim_missing_py = similarity.ImageSimilarity(
        os.path.join(tmp, "no_python.exe"), model_dir)
    sim_missing_py._worker_script = lambda: fake_worker
    try:
        sim_missing_py.embed_image("x")
        check("解释器缺失给可读错误", False)
    except similarity.SimilarityError as e:
        check("解释器缺失给可读错误", "setup_similarity_env.ps1" in str(e), str(e))

    sim_missing_model = similarity.ImageSimilarity(
        sys.executable, os.path.join(tmp, "no_model"))
    sim_missing_model._worker_script = lambda: fake_worker
    try:
        sim_missing_model.embed_image("x")
        check("模型缺失给可读错误", False)
    except similarity.SimilarityError as e:
        check("模型缺失给可读错误", "相似度模型不存在" in str(e), str(e))

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
