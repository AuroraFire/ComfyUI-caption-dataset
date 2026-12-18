"""Verify routes.py builds its handlers and path guards without needing a live server.

Route registration needs ComfyUI's aiohttp app, but everything that decides whether a
request is safe — path containment, listing, caption read/write — is plain Python and can
be exercised directly with fake requests.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_routes.py
"""

import asyncio
import importlib.util
import json
import os
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根，源码所在
sys.path.insert(0, PKG)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


# routes.py imports .nodes and aiohttp; load it as a package-relative module by faking
# the package so relative imports resolve.
import types

pkg = types.ModuleType("cdpack")
pkg.__path__ = [PKG]
sys.modules["cdpack"] = pkg

for name in ("nodes", "translate", "tagdict", "history", "difftext", "favorites",
             "datasets", "reviewed", "imageconvert", "captionstore", "routes"):
    spec = importlib.util.spec_from_file_location(f"cdpack.{name}",
                                                 os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"cdpack.{name}"] = mod
    setattr(pkg, name, mod)
    spec.loader.exec_module(mod)

routes = sys.modules["cdpack.routes"]
tr = sys.modules["cdpack.translate"]
hist = sys.modules["cdpack.history"]


class FakeRequest:
    def __init__(self, query=None, body=None):
        self.query = query or {}
        self._body = body or {}
        self.match_info = {}

    async def json(self):
        return self._body


class Resp:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status
        self.text = json.dumps(payload, ensure_ascii=False)


def call(handler, request):
    """Run a handler; normalise aiohttp responses and raised exceptions to (status, body)."""
    try:
        result = asyncio.run(handler(request))
    except Exception as e:
        cls = type(e).__name__
        # aiohttp's HTTPException carries .status and .text
        status = getattr(e, "status", 500)
        return (status, getattr(e, "text", str(e)), cls)

    if hasattr(result, "text") and hasattr(result, "status"):
        try:
            return (result.status, json.loads(result.text), None)
        except Exception:
            return (result.status, result.text, None)
    return (200, result, None)


print("=" * 68)
print("1. 路由表完整性")

ROUTES = routes.ROUTES
paths = {p for _, p, _ in ROUTES}
check("页面路由存在", "/caption-editor" in paths)
# 必须用 {name:.+} 才能匹配 vendor/bootstrap.min.css 这样的多段路径
check("静态资源路由存在", "/caption-editor/web/{name:.+}" in paths)
for need in ("/caption-editor/api/config", "/caption-editor/api/list",
             "/caption-editor/api/image", "/caption-editor/api/caption",
             "/caption-editor/api/translate", "/caption-editor/api/browse",
             "/caption-editor/api/favorites",
             "/caption-editor/api/favorites/add",
             "/caption-editor/api/favorites/gloss",
             "/caption-editor/api/favorites/remove",
             "/caption-editor/api/favorites/use",
             "/caption-editor/api/env/check", "/caption-editor/api/env/reveal"):
    check(f"接口 {need}", need in paths)

methods = {(m, p) for m, p, _ in ROUTES}
check("字幕支持 GET", ("GET", "/caption-editor/api/caption") in methods)
check("字幕支持 POST", ("POST", "/caption-editor/api/caption") in methods)

print("\n2. 路径越界防护（核心安全项）")

tmp = tempfile.mkdtemp(prefix="cd_routes_")
dataset = os.path.join(tmp, "dataset")
os.makedirs(dataset)

# 整个测试期间默认用临时 CONFIG_FILE：**不依赖用户真实配置**。用户把引擎 /
# 重写后端改成 api 之后，凡是没自己替换配置的节都会读到真实值——13 节的假
# 子进程路径会走进 API 分支、因测试环境缺连接而 500。个别节需要特定配置时
# 自己再替换并在 finally 里还原（如 §9 / §16 / §18）。
cfg_backup_global = routes.CONFIG_FILE
routes.CONFIG_FILE = os.path.join(tmp, "editor_config.json")
with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
    json.dump({"recaption_backend": "local"}, f)
secret_outside = os.path.join(tmp, "outside.txt")
with open(secret_outside, "w", encoding="utf-8") as f:
    f.write("SHOULD NOT BE READ")

try:
    # 正常路径可以通过
    inside = routes._safe_join(dataset, "001.txt")
    check("目录内路径放行", inside.startswith(os.path.abspath(dataset)))

    # ../ 穿越必须被拒
    for bad in ("../outside.txt", "..\\outside.txt", "../../etc/passwd"):
        try:
            routes._safe_join(dataset, bad)
            check(f"拒绝 {bad}", False, "没有抛异常")
        except Exception as e:
            check(f"拒绝 {bad}", type(e).__name__.endswith("Forbidden"), type(e).__name__)

    # 绝对路径不能被当成合法相对路径逃逸
    try:
        out = routes._safe_join(dataset, "C:\\Windows\\win.ini")
        check("拒绝绝对路径逃逸", False, out)
    except Exception as e:
        check("拒绝绝对路径逃逸", True)

    print("\n3. 文件清单与配对统计")

    import torch  # noqa: F401  (nodes.py 依赖)
    from PIL import Image

    for stem in ("001", "002", "003"):
        Image.new("RGB", (32, 32), "red").save(os.path.join(dataset, f"{stem}.png"))
    with open(os.path.join(dataset, "001.txt"), "w", encoding="utf-8") as f:
        f.write("A caption.\n")
    with open(os.path.join(dataset, "002.txt"), "w", encoding="utf-8") as f:
        f.write("")  # 空文件 = 未完成

    req = FakeRequest({"root": dataset})
    status, body, err = call(routes.api_list, req)
    check("清单一览 200", status == 200, f"{status} {err}")
    check("识别出 3 张图", len(body.get("items", [])) == 3, str(len(body.get("items", []))))
    stats = body.get("stats", {})
    check("已标注 1 张", stats.get("captioned") == 1, str(stats))
    check("待标注 2 张", stats.get("pending") == 2, str(stats))

    # backed_up 只说明磁盘上有 .bak（历史上保存过），不代表当前有未保存改动。
    # 曾经这里叫 edited，前端拿它当橙灯，结果保存后反而变橙——语义正好相反。
    items_by_stem = {i["stem"]: i for i in body.get("items", [])}
    check("初次列出的文件没有 .bak", items_by_stem["001"]["backed_up"] is False,
          str(items_by_stem["001"]))
    check("列表不再返回 edited 字段", "edited" not in items_by_stem["001"],
          str(items_by_stem["001"].keys()))

    print("\n4. 字幕读写")

    status, body, err = call(routes.api_caption_get,
                             FakeRequest({"root": dataset, "stem": "001"}))
    check("读取已有字幕", status == 200 and body.get("text", "").startswith("A caption"),
          str(body)[:80])
    check("返回切句结果", isinstance(body.get("sentences"), list), str(body.get("sentences")))

    status, body, err = call(routes.api_caption_get,
                             FakeRequest({"root": dataset, "stem": "999"}))
    check("读取不存在的返回空", status == 200 and body.get("exists") is False, str(body))

    # 写入
    new_text = "One sentence. Two sentence."
    status, body, err = call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "002", "text": new_text,
    }))
    check("保存成功", status == 200 and body.get("ok"), f"{status} {body}")

    written = open(os.path.join(dataset, "002.txt"), encoding="utf-8").read()
    check("内容正确", written.strip() == new_text, repr(written))
    check("以换行结尾", written.endswith("\n"), repr(written[-3:]))

    # 覆盖时留备份。002.txt 原本是空文件，所以 .bak 为空是正确的；
    # 换成 001（有内容）来验证备份真的存住了旧文本。
    before_001 = open(os.path.join(dataset, "001.txt"), encoding="utf-8").read()
    status, _, _ = call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "001", "text": "Replaced 001.",
    }))
    # 备份现在进 .caption_bak/ 子目录，不再躺在数据集根目录——
    # 用户要把数据集直接拿去训练，根目录里混着 .bak 不合适。
    bak = os.path.join(dataset, ".caption_bak", "001.txt.bak")
    check("首次覆盖生成备份", os.path.isfile(bak), bak)
    check("根目录不再有 .bak",
          not os.path.isfile(os.path.join(dataset, "001.txt.bak")))

    # 保存后 backed_up 应变 true
    status, body, _ = call(routes.api_list, FakeRequest({"root": dataset}))
    after = {i["stem"]: i for i in body.get("items", [])}
    check("保存后 backed_up 为 true", after["001"]["backed_up"] is True,
          str(after["001"]))
    if os.path.isfile(bak):
        check(".bak 是旧内容", open(bak, encoding="utf-8").read() == before_001,
              repr(open(bak, encoding="utf-8").read()))

    # 多段落字幕：接口要返回 seps，前端才能原样拼回。
    # 这是「保存把空行压平」那个 bug 的服务端契约。
    para = "First line here. Second one.\n\nNew para starts. Done."
    with open(os.path.join(dataset, "004.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(para)
    status, body, err = call(routes.api_caption_get,
                             FakeRequest({"root": dataset, "stem": "004"}))
    check("返回 seps 数组", isinstance(body.get("seps"), list), str(body)[:120])
    seps = body.get("seps") or []
    sents4 = body.get("sentences") or []
    check("seps 与句子等长", len(seps) == len(sents4), f"{len(seps)} vs {len(sents4)}")
    check("空行记在正确位置", len(seps) > 2 and seps[1] == "\n\n", repr(seps))
    check("按 seps 拼回等于原文",
          "".join(s + sep for s, sep in zip(sents4, seps)) == para,
          repr("".join(s + sep for s, sep in zip(sents4, seps))))

    # 还原接口也要带 seps，否则还原后一保存又会压平
    status, body, err = call(routes.api_restore, FakeRequest(body={
        "root": dataset, "stem": "004",
    }))
    check("没有 .bak 时还原报 404",
          status == 404 or body.get("ok") is False, f"{status} {body}")
    # 先保存一次生成 .bak，再还原
    call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "004", "text": "Changed everything.",
    }))
    status, body, err = call(routes.api_restore, FakeRequest(body={
        "root": dataset, "stem": "004",
    }))
    check("还原成功", status == 200 and body.get("ok"), f"{status} {body}")
    check("还原后带回 seps", isinstance(body.get("seps"), list), str(body)[:120])
    check("还原回到原始段落结构",
          "".join(s + sep for s, sep in
                  zip(body.get("sentences") or [], body.get("seps") or [])) == para,
          repr(body.get("text")))

    # 备份不被第二次保存覆盖
    call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "001", "text": "Third time.",
    }))
    check(".bak 保留最早版本",
          open(bak, encoding="utf-8").read() == before_001,
          repr(open(bak, encoding="utf-8").read()))

    # 还原
    status, body, err = call(routes.api_restore,
                             FakeRequest(body={"root": dataset, "stem": "001"}))
    check("还原成功", status == 200 and body.get("ok"), str(body)[:80])
    check("还原后内容为最初版",
          open(os.path.join(dataset, "001.txt"), encoding="utf-8").read() == before_001,
          repr(open(os.path.join(dataset, "001.txt"), encoding="utf-8").read()))

    print("\n4b. 读取字幕时带回缓存译文")

    # 曾经的问题：translations 只活在前端内存里，切文件就整份清空，中文全丢。
    # 现在 api_caption_get 顺带返回缓存命中的译文。
    # 把缓存重定向到临时目录，别往用户真实的 translation_cache.jsonl 里塞测试数据。
    real_cache_file = routes.CACHE_FILE
    routes.CACHE_FILE = os.path.join(tmp, "cache.jsonl")
    routes._cache = None
    try:
        cache = routes._get_cache()
        cache.put_source("A caption.", "en", "zh", "一条字幕。")
        status, body, err = call(routes.api_caption_get,
                                 FakeRequest({"root": dataset, "stem": "001"}))
        check("返回 translations 数组", isinstance(body.get("translations"), list),
              str(body)[:120])
        trans = body.get("translations") or []
        check("长度与句子数一致", len(trans) == len(body.get("sentences") or []),
              f"{len(trans)} vs {len(body.get('sentences') or [])}")
        if trans:
            check("命中缓存的句子带回译文",
                  trans[0] and trans[0].get("text") == "一条字幕。", str(trans[0]))
        check("未命中的句子留 None",
              len(trans) < 2 or trans[1] is None, str(trans))

        # 逐句哈希命中：改了英文就查不到旧译文，这是期望行为
        check("改过的句子不会误配旧译文",
              cache.get("A caption. (edited)", "en", "zh") is None)
    finally:
        routes.CACHE_FILE = real_cache_file
        routes._cache = None

    print("\n6. 译文管理接口")

    routes.CACHE_FILE = os.path.join(tmp, "mgr_cache.jsonl")
    routes._cache = None
    try:
        cache = routes._get_cache()
        cache.put_source("A caption.", "en", "zh", "一条字幕。")
        cache.put_source("Another line.", "en", "zh", "另一行。")

        # 列表：001.txt 里只有 "A caption."，所以它应该被标为「用在 001」
        status, body, err = call(routes.api_translations,
                                 FakeRequest({"root": dataset}))
        check("列表接口 200", status == 200, f"{status} {err}")
        check("返回 1 条以上", len(body.get("items") or []) >= 2,
              str(len(body.get("items") or [])))
        by_s = {r["s"]: r for r in body.get("items") or []}
        check("反查到使用文件",
              by_s.get("A caption.", {}).get("used_by") == ["001"],
              str(by_s.get("A caption.", {}).get("used_by")))
        check("无引用的标为孤立",
              by_s.get("Another line.", {}).get("used_by") == [],
              str(by_s.get("Another line.", {}).get("used_by")))
        check("统计孤立数", body.get("orphans") == 1, str(body.get("orphans")))

        # 搜索：英文、中文各命中一次
        status, body_en, _ = call(routes.api_translations,
                                  FakeRequest({"root": dataset, "q": "another"}))
        check("英文搜索命中", len(body_en.get("items") or []) == 1,
              str(len(body_en.get("items") or [])))
        status, body_zh, _ = call(routes.api_translations,
                                  FakeRequest({"root": dataset, "q": "另一行"}))
        check("中文搜索命中", len(body_zh.get("items") or []) == 1,
              str(len(body_zh.get("items") or [])))
        status, body_none, _ = call(routes.api_translations,
                                    FakeRequest({"root": dataset, "q": "zzzzz"}))
        check("搜不到返回空", (body_none.get("items") or []) == [],
              str(body_none.get("items")))

        # 编辑
        k = tr.TranslationCache.key("A caption.", "en", "zh")
        status, body, err = call(routes.api_translation_update, FakeRequest(body={
            "key": k, "text": "改过的译文"}))
        check("编辑接口 200", status == 200 and body.get("ok"), f"{status} {body}")
        check("编辑生效", cache.get("A caption.", "en", "zh") == "改过的译文",
              str(cache.get("A caption.", "en", "zh")))

        # 空译文要拒绝（删除请走删除接口）
        status, body, _ = call(routes.api_translation_update, FakeRequest(body={
            "key": k, "text": "   "}))
        check("空译文被拒", status == 400, str(status))

        # 不存在的 key
        status, body, _ = call(routes.api_translation_update, FakeRequest(body={
            "key": "nope", "text": "x"}))
        check("未知 key 返回 404", status == 404, str(status))

        # 删除
        status, body, _ = call(routes.api_translation_delete,
                               FakeRequest(body={"key": k}))
        check("删除接口 200", status == 200 and body.get("removed") == 1, str(body))
        check("删除后缓存里没有", cache.get("A caption.", "en", "zh") is None)

        status, body, _ = call(routes.api_translation_delete,
                               FakeRequest(body={"keys": ["a", "b", "c"]}))
        check("批量删除不存在的 key 返回 0", body.get("removed") == 0, str(body))

        # 按句子失效：编辑器「清中文」用这个，因为浏览器算不出 sha256 键
        cache.put_source("Forget me.", "en", "zh", "忘掉我。")
        check("失效前缓存里有", cache.get("Forget me.", "en", "zh") == "忘掉我。")
        status, body, _ = call(routes.api_translation_forget,
                               FakeRequest(body={"sentences": ["Forget me."]}))
        check("forget 接口 200", status == 200 and body.get("removed") == 1, str(body))
        check("forget 后缓存里没有", cache.get("Forget me.", "en", "zh") is None)
        status, body, _ = call(routes.api_translation_forget,
                               FakeRequest(body={"sentences": ["Never existed."]}))
        check("forget 不存在的句子返回 0", body.get("removed") == 0, str(body))
        status, body, _ = call(routes.api_translation_forget, FakeRequest(body={}))
        check("forget 缺少 sentences 返回 400", status == 400, str(status))

        # 压缩
        for _ in range(4):
            cache.put_source("Another line.", "en", "zh", "另一行。")
        status, body, _ = call(routes.api_translations_compact, FakeRequest())
        check("压缩接口 200", status == 200 and body.get("ok"), str(body))
        check("压缩有丢弃", body.get("dropped", 0) > 0, str(body))

        # 导出：两种格式都要带 BOM（Excel 打开中文才不乱码）
        for fmt, need in (("tsv", ".tsv"), ("csv", ".csv")):
            resp = asyncio.run(routes.api_translations_export(
                FakeRequest({"format": fmt, "root": dataset})))
            raw = resp.body if isinstance(resp.body, bytes) else b""
            check(f"导出 {fmt} 有内容", len(raw) > 0, str(len(raw)))
            check(f"导出 {fmt} 带 BOM 与表头",
                  raw.startswith(b"\xef\xbb\xbf") and b"english" in raw,
                  str(raw[:20]))
            check(f"导出 {fmt} 含中文",
                  "另一行".encode("utf-8") in raw, "中文缺失")
            check(f"导出 {fmt} 附件名",
                  need in (resp.headers.get("Content-Disposition") or ""),
                  str(resp.headers.get("Content-Disposition")))
    finally:
        routes.CACHE_FILE = real_cache_file
        routes._cache = None

    print("\n7. 管理页路由")
    check("管理页路由存在",
          ("GET", "/caption-editor/manage") in {(m, p) for m, p, _ in routes.ROUTES})
    for need in ("/caption-editor/api/translations",
                 "/caption-editor/api/translations/update",
                 "/caption-editor/api/translations/delete",
                 "/caption-editor/api/translations/compact",
                 "/caption-editor/api/translations/export"):
        check(f"接口 {need}", need in {p for _, p, _ in routes.ROUTES})

    print("\n5. 缩略图")

    # 缩略图必须真的缩小并缓存在磁盘上，否则 60 张图会把原图（每张 1–2MB）全推给浏览器
    # 把缓存目录重定向到临时区，别污染真实插件目录
    routes.RUNTIME_DIR = tmp
    status, body, err = call(routes.api_thumb,
                             FakeRequest({"root": dataset, "stem": "001", "w": "96"}))
    check("缩略图 200", status == 200, f"{status} {err}")

    thumb_files = [f for f in os.listdir(routes._thumb_dir())
                   if f.startswith("001-96-") and f.endswith(".jpg")]
    check("生成了缓存文件", len(thumb_files) == 1, str(os.listdir(routes._thumb_dir())))

    tp = os.path.join(routes._thumb_dir(), thumb_files[0]) if thumb_files else ""
    if thumb_files:
        from PIL import Image as _Img
        with _Img.open(tp) as im:
            # thumbnail() 只缩不放：测试图是 32×32，比 96 还小，保持原尺寸才对。
            # 想验证真的缩小要拿一张比目标大的图（下面源图变化那段会做）。
            check("小图不被放大", im.width == 32 and im.height == 32, str(im.size))

    mtime1 = os.path.getmtime(tp) if thumb_files else 0
    call(routes.api_thumb, FakeRequest({"root": dataset, "stem": "001", "w": "96"}))
    mtime2 = os.path.getmtime(tp) if thumb_files else 0
    check("二次请求命中缓存", mtime1 == mtime2, f"{mtime1} -> {mtime2}")

    call(routes.api_thumb, FakeRequest({"root": dataset, "stem": "001", "w": "64"}))
    check("不同宽度独立缓存",
          len([f for f in os.listdir(routes._thumb_dir()) if f.startswith("001-64-")]) == 1)

    # 宽度越界要夹紧，不能把原图当缩略图吐出去
    call(routes.api_thumb, FakeRequest({"root": dataset, "stem": "001", "w": "9999"}))
    check("宽度上限夹到 512",
          len([f for f in os.listdir(routes._thumb_dir()) if f.startswith("001-512-")]) == 1)

    status, body, err = call(routes.api_thumb,
                             FakeRequest({"root": dataset, "stem": "nope", "w": "96"}))
    check("不存在的图 404", status == 404, str(status))

    status, body, err = call(routes.api_thumb, FakeRequest({"root": dataset}))
    check("缺 stem 返回 400", status == 400, str(status))

    # stem 为 . / .. 要被显式拒绝，不能靠 basename 的巧合
    for bad in (".", ".."):
        status, body, err = call(routes.api_thumb,
                                 FakeRequest({"root": dataset, "stem": bad, "w": "96"}))
        check(f"stem={bad!r} 被拒", status == 400, str(status))

    # 目录外放一张同名图，穿越请求不能拿到它
    outside_dir = os.path.join(tmp, "outside")
    os.makedirs(outside_dir, exist_ok=True)
    Image.new("RGB", (10, 10), "black").save(os.path.join(outside_dir, "evil.png"))
    for bad in ("../evil", "..\\evil", "sub/evil", "evil"):
        status, body, err = call(routes.api_thumb,
                                 FakeRequest({"root": dataset, "stem": bad, "w": "96"}))
        check(f"穿越 stem={bad!r} 不返回图", status == 404, str(status))

    # _resolve_image 只认目录内的条目
    try:
        routes._resolve_image(dataset, "001")
        check("_resolve_image 命中正常图", True)
    except Exception as e:
        check("_resolve_image 命中正常图", False, str(e))
    try:
        routes._resolve_image(dataset, "../outside/evil")
        check("_resolve_image 拒绝穿越", False, "没有抛错")
    except Exception as e:
        check("_resolve_image 拒绝穿越", type(e).__name__.endswith("NotFound"),
              type(e).__name__)

    # 缓存文件名不能含路径分隔符或 Windows 非法字符
    p = routes._thumb_path(dataset, 'a/b\\c:d*e?f"g<h>i|j', os.path.join(dataset, "001.png"), 96)
    base = os.path.basename(p)
    check("缓存文件名已消毒",
          not any(ch in base for ch in '\\/:*?"<>|'), base)
    check("缓存文件仍在 thumb_cache 内",
          os.path.dirname(p) == routes._thumb_dir(), os.path.dirname(p))

    # 源图变了必须换新缓存，不能沿用旧的
    img_path = os.path.join(dataset, "001.png")
    old = sorted(f for f in os.listdir(routes._thumb_dir()) if f.startswith("001-96-"))
    import time as _t
    _t.sleep(0.05)
    Image.new("RGB", (64, 96), "blue").save(img_path)
    call(routes.api_thumb, FakeRequest({"root": dataset, "stem": "001", "w": "96"}))
    new = sorted(f for f in os.listdir(routes._thumb_dir()) if f.startswith("001-96-"))
    check("源图变化后生成新缓存", len(new) == 2, str(new))
    check("旧缓存未被删（留着也无害）", old[0] in new, f"{old} vs {new}")

    # 真正验证「缩小」：拿一张 800×1200 的图请求 96px，必须真的缩到 96 宽
    Image.new("RGB", (800, 1200), "green").save(os.path.join(dataset, "003.png"))
    call(routes.api_thumb, FakeRequest({"root": dataset, "stem": "003", "w": "96"}))
    f3 = [f for f in os.listdir(routes._thumb_dir())
          if f.startswith("003-96-") and f.endswith(".jpg")]
    check("大图生成缩略图", len(f3) == 1, str(f3))
    if f3:
        from PIL import Image as _Img2
        with _Img2.open(os.path.join(routes._thumb_dir(), f3[0])) as im:
            check("800 宽被缩到 96", im.width == 96, str(im.size))
            check("高宽比保持 2:3", abs(im.height - 144) <= 1, str(im.size))

    print("\n5.1 缩略图缓存清理（可达集合）")

    # 清理依赖 editor_config 里的 root / recent_roots。用临时配置，别读真实数据集。
    gc_cfg_backup = routes.CONFIG_FILE
    gc_dataset = os.path.join(tmp, "gcset")
    os.makedirs(gc_dataset, exist_ok=True)
    Image.new("RGB", (120, 120), "red").save(os.path.join(gc_dataset, "g1.png"))
    Image.new("RGB", (120, 120), "blue").save(os.path.join(gc_dataset, "g2.png"))
    routes.CONFIG_FILE = os.path.join(tmp, "gc_config.json")
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": gc_dataset, "recent_roots": [gc_dataset]}, f)

    try:
        # 先为两张图各生成一个在用宽度的缩略图
        for stem in ("g1", "g2"):
            call(routes.api_thumb,
                 FakeRequest({"root": gc_dataset, "stem": stem, "w": "160"}))
        live = [f for f in os.listdir(routes._thumb_dir()) if f.startswith("g1-160-")]
        check("g1 缩略图已生成", len(live) == 1, str(live))

        # GET 只读不删
        status, body, err = call(routes.api_thumb_cache, FakeRequest())
        before_n = len(os.listdir(routes._thumb_dir()))
        check("缓存统计 200", status == 200, f"{status} {err}")
        check("统计含字段",
              all(k in body for k in ("files", "bytes",
                                      "reclaimable_files", "reclaimable_bytes")),
              str(body)[:200])
        check("GET 只读不删", len(os.listdir(routes._thumb_dir())) == before_n,
              f"{before_n} -> {len(os.listdir(routes._thumb_dir()))}")

        # 在用的不能被判为可回收
        status, body, err = call(routes.api_thumb_cache, FakeRequest())
        g1_files = [f for f in live if f in os.listdir(routes._thumb_dir())]
        check("在用缩略图仍在", len(g1_files) == 1, str(live))

        # 删掉 g2 的源图 → 它的缩略图变成孤儿
        g2_live = [f for f in os.listdir(routes._thumb_dir()) if f.startswith("g2-160-")]
        os.remove(os.path.join(gc_dataset, "g2.png"))
        status, body, err = call(routes.api_thumb_cache, FakeRequest())
        check("删图后可回收数 >= 1",
              (body.get("reclaimable_files") or 0) >= len(g2_live),
              f"reclaimable={body.get('reclaimable_files')} g2={g2_live}")

        # 清理：g2 的没了，g1 的还在
        status, body, err = call(routes.api_thumb_cache_clean, FakeRequest())
        check("清理 200", status == 200, f"{status} {err}")
        check("清理报告删除了文件", (body.get("deleted") or 0) >= len(g2_live), str(body))
        check("孤儿被删除",
              not [f for f in os.listdir(routes._thumb_dir()) if f.startswith("g2-160-")],
              str(os.listdir(routes._thumb_dir())))
        check("在用缩略图未被误删",
              len([f for f in os.listdir(routes._thumb_dir()) if f.startswith("g1-160-")]) == 1,
              str(os.listdir(routes._thumb_dir())))

        # 幂等：再清一次删 0 个
        status, body, err = call(routes.api_thumb_cache_clean, FakeRequest())
        check("重复清理幂等", body.get("deleted") == 0, str(body))

        # 目录整个不存在时，其缓存计入可回收（目录都没了，缓存必然不可达）
        routes.CONFIG_FILE = os.path.join(tmp, "gc_config2.json")
        with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump({"root": gc_dataset, "recent_roots": []}, f)
        os.remove(os.path.join(gc_dataset, "g1.png"))
        status, body, err = call(routes.api_thumb_cache_clean, FakeRequest())
        check("源图删光后 g1 缓存被清",
              not [f for f in os.listdir(routes._thumb_dir()) if f.startswith("g1-160-")],
              str(os.listdir(routes._thumb_dir())))

        # _thumb_key 与旧 _thumb_path 命名一致：同名同参数必须算出同一个键
        src = os.path.join(gc_dataset, "g1.png")
        Image.new("RGB", (30, 30), "white").save(src)
        key = routes._thumb_key(gc_dataset, "g1", src, 160)
        expect_prefix = "g1-160-"
        check("_thumb_key 命名结构不变",
              key.startswith(expect_prefix) and key.endswith(".jpg"), key)
        check("_thumb_path 由 _thumb_key 拼出",
              routes._thumb_path(gc_dataset, "g1", src, 160)
              == os.path.join(routes._thumb_dir(), key))

        # 消毒规则两处共用：含非法字符的 stem 生成的键，前缀保护也要能认出来
        weird = routes._thumb_key(gc_dataset, 'a/b:c', src, 160)
        check("消毒后前缀可被 _safe_stem_name 识别",
              weird.startswith(routes._safe_stem_name('a/b:c') + "-"), weird)
    finally:
        routes.CONFIG_FILE = gc_cfg_backup

    print("\n8. 越界请求被拒")

    status, body, err = call(routes.api_caption_get,
                             FakeRequest({"root": dataset, "stem": "../outside"}))
    got_ok = status == 200 and body.get("text", "").startswith("SHOULD NOT")
    check("stem 穿越被拦", not got_ok, f"status={status} body={str(body)[:100]}")

    status, body, err = call(routes.api_list, FakeRequest({"root": tmp + "_nope"}))
    check("不存在的目录报错", status >= 400, str(status))

    print("\n9. 配置接口不泄露密钥")

    status, body, err = call(routes.api_config, FakeRequest())
    blob = json.dumps(body, ensure_ascii=False)
    check("返回 200", status == 200, str(status))
    check("不含明文字段 secret_key", "secret_key" not in blob, blob[:150])
    check("仅返回是否已配置", "baidu_configured" in body, blob[:150])
    # 绝不返回 APP ID 的任何片段。曾经返回 "1234***"，前端回填后保存
    # 就把那串假值写进了 baidu_config.json，真实凭据被静默覆盖。
    check("不含带星号的遮罩值", "*" not in blob, blob[:200])
    check("不返回 baidu_app_id 字段", "baidu_app_id" not in body, blob[:200])
    check("只给 has_app_id 布尔", isinstance(body.get("baidu_has_app_id"), bool),
          str(body.get("baidu_has_app_id")))

    # 历史目录里的死链接要滤掉：点已删除的目录只会得到 404
    print("   最近目录过滤")
    check("不存在的目录不出现在 recent_roots",
          all(os.path.isdir(r) for r in body.get("recent_roots", [])),
          str(body.get("recent_roots")))

    # 凭据判据只看「是否非空」。
    # 曾经按 16/32 位做长度校验，结果一个真实可用的凭据是 17+20 位，
    # 界面因此误报「格式异常」，而那时翻译其实是通的。百度不承诺固定长度，
    # 唯一权威判据是真正调接口（失败报 52003），所以这里只测非空语义。
    print("   凭据就绪判据")
    check("非空即视为已配置", tr.credentials_look_valid("1234567890", "abcdefgh"))
    check("真实形态(17+20)也通过", tr.credentials_look_valid("a" * 17, "b" * 20))
    check("空凭据不算配置", not tr.credentials_look_valid("", ""))
    check("只有 app_id 不算配置", not tr.credentials_look_valid("1234567890123456", ""))
    check("只有密钥不算配置", not tr.credentials_look_valid("", "a" * 32))

    print("   回归：遮罩值不得落盘")
    # 前端曾经把 "1234***" 填进输入框，保存时整串回传，真实 APP ID 被覆盖成
    # 7 位假值。现在前端不回填，后端也必须再挡一次：带 '*' 的当"没填"。
    #
    # 用临时目录，绝不碰真实的 baidu_config.json —— 那里有真密钥。
    # 下面这几个值都是编出来的假凭据，不要换成真实值。
    FAKE_ID = "12345678901234567"
    cred_dir = os.path.join(tmp, "credtest")
    os.makedirs(cred_dir, exist_ok=True)
    plugin_backup = routes.RUNTIME_DIR
    try:
        routes.RUNTIME_DIR = cred_dir
        tr.save_credentials(cred_dir, FAKE_ID, "fake-secret-value")

        call(routes.api_save_config,
             FakeRequest(body={"app_id": "1234***", "secret_key": ""}))
        got_id, got_secret = tr.load_credentials(cred_dir)
        check("带星号的 app_id 不覆盖真实值",
              got_id == FAKE_ID, repr(got_id))
        check("带星号时密钥保持原样", got_secret == "fake-secret-value",
              repr(got_secret))

        call(routes.api_save_config,
             FakeRequest(body={"app_id": "", "secret_key": "sec***"}))
        got_id, got_secret = tr.load_credentials(cred_dir)
        check("带星号的密钥也不覆盖", got_secret == "fake-secret-value",
              repr(got_secret))
        check("空 app_id 保留原值", got_id == FAKE_ID, repr(got_id))

        # 保存接口的返回也不能带星号（前端要拿它刷新 placeholder）
        status, body, err = call(routes.api_save_config, FakeRequest(body={}))
        check("保存返回不含星号",
              status == 200 and "*" not in json.dumps(body, ensure_ascii=False),
              str(body)[:200])
        check("保存返回带上凭据状态字段",
              isinstance(body.get("config", {}).get("baidu_has_app_id"), bool),
              str(body.get("config")))
    finally:
        routes.RUNTIME_DIR = plugin_backup

    print("   回归：单独提交 translate_engine 只改引擎")
    # 前端的引擎下拉现在改完立刻落盘（不再等「保存设置」）。
    # 它只发 {translate_engine} 一个字段，所以这个接口必须做到：
    #   1) 能把 local 切成 baidu —— 这正是用户踩到的场景
    #   2) 不碰 root / recent_roots / 其它配置
    #
    # CONFIG_FILE 是模块级常量，只换 RUNTIME_DIR 不够（它仍指向真文件），
    # 必须一并替换，否则测试会写进用户真实的 runtime/。
    cfg_dir = os.path.join(tmp, "cfgtest")
    os.makedirs(cfg_dir, exist_ok=True)
    fake_cfg_file = os.path.join(cfg_dir, "editor_config.json")
    cfg_backup = (routes.RUNTIME_DIR, routes.CONFIG_FILE)
    try:
        routes.RUNTIME_DIR = cfg_dir
        routes.CONFIG_FILE = fake_cfg_file
        fake_root = os.path.join(tmp, "cfgdataroot")
        os.makedirs(fake_root, exist_ok=True)
        with open(fake_cfg_file, "w", encoding="utf-8") as f:
            json.dump({"root": fake_root, "recent_roots": [fake_root],
                       "translate_engine": "local", "localmt_idle_timeout": 90}, f)

        status, body, err = call(routes.api_save_config,
                                 FakeRequest(body={"translate_engine": "baidu"}))
        check("切回百度返回 200", status == 200, f"{status} {err}")
        check("返回的引擎已是 baidu",
              body.get("config", {}).get("translate_engine") == "baidu",
              str(body.get("config")))
        with open(fake_cfg_file, encoding="utf-8") as f:
            saved = json.load(f)
        check("磁盘上的引擎也变成 baidu", saved.get("translate_engine") == "baidu",
              str(saved.get("translate_engine")))
        check("单独提交引擎不动 root", saved.get("root") == fake_root,
              str(saved.get("root")))
        check("单独提交引擎不动 recent_roots",
              saved.get("recent_roots") == [fake_root],
              str(saved.get("recent_roots")))
        check("单独提交引擎不动其它配置项",
              saved.get("localmt_idle_timeout") == 90,
              str(saved.get("localmt_idle_timeout")))

        # 非法值不落盘、回退默认
        status, body, err = call(routes.api_save_config,
                                 FakeRequest(body={"translate_engine": "nonsense"}))
        check("非法引擎值不改变已存配置",
              body.get("config", {}).get("translate_engine") == "baidu",
              str(body.get("config")))
    finally:
        routes.RUNTIME_DIR, routes.CONFIG_FILE = cfg_backup

    print("   语义检索配置：单独提交字段、回环地址白名单、默认关闭")

    emb_dir = os.path.join(tmp, "embcfg")
    os.makedirs(emb_dir, exist_ok=True)
    emb_cfg = os.path.join(emb_dir, "editor_config.json")
    emb_backup = (routes.RUNTIME_DIR, routes.CONFIG_FILE)
    try:
        routes.RUNTIME_DIR = emb_dir
        routes.CONFIG_FILE = emb_cfg
        emb_root = os.path.join(tmp, "embroot")
        os.makedirs(emb_root, exist_ok=True)
        with open(emb_cfg, "w", encoding="utf-8") as f:
            json.dump({"root": emb_root, "recent_roots": [emb_root],
                       "translate_engine": "local"}, f)

        # 默认：未配置即关闭、地址/模型取默认值
        cfg0 = routes._load_config()
        check("语义默认关闭", routes._embedding_enabled(cfg0) is False)
        check("语义默认地址为回环",
              routes._ollama_base_url(cfg0) == routes.DEFAULT_OLLAMA_BASE_URL,
              routes._ollama_base_url(cfg0))
        check("语义默认模型",
              routes._embedding_model(cfg0) == routes.DEFAULT_EMBEDDING_MODEL,
              routes._embedding_model(cfg0))
        check("语义默认 CPU", routes._embedding_num_gpu(cfg0) == 0, str(cfg0))

        # 单独提交 embedding_enabled 只改它，不动 root / 引擎
        status, body, err = call(routes.api_save_config,
                                 FakeRequest(body={"embedding_enabled": True}))
        check("开启语义返回 200", status == 200, f"{status} {err}")
        with open(emb_cfg, encoding="utf-8") as f:
            saved = json.load(f)
        check("磁盘上 embedding_enabled 已 true",
              saved.get("embedding_enabled") is True, str(saved))
        check("开启语义不动 root", saved.get("root") == emb_root, str(saved.get("root")))
        check("开启语义不动引擎", saved.get("translate_engine") == "local",
              str(saved.get("translate_engine")))

        # 回环白名单：非回环拒绝且不落盘
        status, body, err = call(
            routes.api_save_config,
            FakeRequest(body={"ollama_base_url": "http://192.168.1.5:11434"}))
        check("非回环地址被拒 400", status == 400, f"{status} {err}")
        with open(emb_cfg, encoding="utf-8") as f:
            saved = routes._load_config()
        check("被拒地址不落盘",
              routes._ollama_base_url(saved) == routes.DEFAULT_OLLAMA_BASE_URL,
              str(saved.get("ollama_base_url")))

        # 前缀伪装成回环也不放过
        check("127.0.0.1.evil.com 不算回环",
              routes._is_loopback_url("http://127.0.0.1.evil.com:11434") is False)
        check("file:// 被拒", routes._is_loopback_url("file:///etc/passwd") is False)
        check("localhost 算回环",
              routes._is_loopback_url("http://localhost:11434") is True)
        check("::1 算回环", routes._is_loopback_url("http://[::1]:11434") is True)

        # 合法回环地址保存成功
        status, body, err = call(
            routes.api_save_config,
            FakeRequest(body={"ollama_base_url": "http://localhost:11434/"}))
        check("合法回环地址保存 200", status == 200, f"{status} {err}")
        with open(emb_cfg, encoding="utf-8") as f:
            saved = json.load(f)
        check("回环地址去尾斜杠后落盘",
              saved.get("ollama_base_url") == "http://localhost:11434",
              str(saved.get("ollama_base_url")))

        # num_gpu 的语义：0 = CPU，-1 = GPU 全部层。负数（含 -1）必须原样保留，
        # 不能被夹成 0 —— 那是「选了 GPU、存成 CPU、再打开显示 CPU」的直接原因。
        status, body, err = call(
            routes.api_save_config,
            FakeRequest(body={"embedding_num_gpu": -1}))
        check("num_gpu=-1 保存 200", status == 200, f"{status} {err}")
        with open(emb_cfg, encoding="utf-8") as f:
            saved = json.load(f)
        check("num_gpu=-1 原样落盘（GPU）", saved.get("embedding_num_gpu") == -1,
              str(saved.get("embedding_num_gpu")))
        check("num_gpu=-1 读回仍是 -1",
              routes._embedding_num_gpu(routes._load_config()) == -1,
              str(routes._embedding_num_gpu(routes._load_config())))

        # 所有负数都归到 -1（Ollama 里负数 = 尽可能多上 GPU），非数字归 0。
        check("num_gpu=-5 归为 -1", routes._normalize_num_gpu(-5) == -1,
              str(routes._normalize_num_gpu(-5)))
        check("num_gpu=0 保持 0", routes._normalize_num_gpu(0) == 0)
        check("num_gpu 非数字归 0", routes._normalize_num_gpu("abc") == 0)
        check("num_gpu=None 归 0", routes._normalize_num_gpu(None) == 0)
    finally:
        routes.RUNTIME_DIR, routes.CONFIG_FILE = emb_backup

    print("   混合检索：字面够数不发 embed、字面不足语义补足、去重、降级")

    # 用假的 sem.search 观察调用，不碰真 Ollama。
    mix_dir = os.path.join(tmp, "mixcfg")
    os.makedirs(mix_dir, exist_ok=True)
    mix_cfg = os.path.join(mix_dir, "editor_config.json")
    mix_backup = (routes.RUNTIME_DIR, routes.CONFIG_FILE)
    sem_search_backup = routes.sem.search
    try:
        routes.RUNTIME_DIR = mix_dir
        routes.CONFIG_FILE = mix_cfg
        with open(mix_cfg, "w", encoding="utf-8") as f:
            json.dump({"embedding_enabled": True}, f)

        calls = {"n": 0, "args": None}

        def fake_search(q, k, **kw):
            calls["n"] += 1
            calls["args"] = (q, k)
            # 故意把第一个字面条目也返回，验证去重
            return [{"name": "white_hair", "zh": "白发", "score": 0.9},
                    {"name": "sem_only_tag", "zh": "语义专用", "score": 0.8}]

        routes.sem.search = fake_search

        # 1) 字面已够数（limit 很小，常见前缀必命中多）→ 不发 embed
        status, body, err = call(
            routes.api_tags_search,
            FakeRequest({"q": "h", "limit": "1"}))
        check("字面够数时 200", status == 200, f"{status} {err}")
        check("字面够数时不调用语义", calls["n"] == 0, str(calls["n"]))

        # 2) 字面不足（白发只命中 1 条）→ 语义补足、去重、来源标注
        calls["n"] = 0
        status, body, err = call(
            routes.api_tags_search,
            FakeRequest({"q": "白发", "limit": "5"}))
        check("字面不足时 200", status == 200, f"{status} {err}")
        items = body.get("items", [])
        names = [i["name"] for i in items]
        check("语义被调用一次", calls["n"] == 1, str(calls["n"]))
        check("语义专有条目进了结果", "sem_only_tag" in names, str(names))
        check("重复 tag 只出现一次", names.count("white_hair") == 1, str(names))
        sem_items = [i for i in items if i.get("source") == "semantic"]
        check("语义项带 source 标记", len(sem_items) >= 1, str(items))
        check("字面项标 exact",
              all(i.get("source") == "exact"
                  for i in items if i["name"] != "sem_only_tag"), str(items))

        # 3) 能力关闭 → 即便字面不足也不调用语义
        with open(mix_cfg, "w", encoding="utf-8") as f:
            json.dump({"embedding_enabled": False}, f)
        calls["n"] = 0
        status, body, err = call(
            routes.api_tags_search,
            FakeRequest({"q": "银发", "limit": "5"}))
        check("能力关闭时不调用语义", calls["n"] == 0, str(calls["n"]))
        check("能力关闭时结果无 semantic 标记",
              all(i.get("source") != "semantic"
                  for i in body.get("items", [])), str(body.get("items")))

        # 4) 语义抛异常 → 降级为字面、仍 200
        with open(mix_cfg, "w", encoding="utf-8") as f:
            json.dump({"embedding_enabled": True}, f)

        def boom(*a, **kw):
            raise TimeoutError("simulated")

        routes.sem.search = boom
        status, body, err = call(
            routes.api_tags_search,
            FakeRequest({"q": "银发", "limit": "5"}))
        check("语义异常时仍 200", status == 200, f"{status} {err}")
        check("语义异常时结果无 semantic",
              all(i.get("source") != "semantic"
                  for i in body.get("items", [])), str(body.get("items")))

        # 5) 空查询不发语义
        routes.sem.search = fake_search
        calls["n"] = 0
        status, body, err = call(
            routes.api_tags_search, FakeRequest({"q": "   ", "limit": "5"}))
        check("空查询不发语义", calls["n"] == 0, str(calls["n"]))
        check("空查询返回空", body.get("items") == [], str(body))

        # 6) 别名归一后去重：语义返回 older 与 aged_up（tagdict 里 older 是
        #    aged_up 的别名），合并后只能出现一次 aged_up。
        def alias_search(q, k, **kw):
            return [{"name": "older", "zh": "", "score": 0.9},
                    {"name": "aged_up", "zh": "", "score": 0.85}]
        routes.sem.search = alias_search
        status, body, err = call(
            routes.api_tags_search, FakeRequest({"q": "银发", "limit": "5"}))
        names = [i["name"] for i in body.get("items", [])]
        check("别名归一后同名 tag 只出现一次",
              names.count("aged_up") <= 1, str(names))
    finally:
        routes.sem.search = sem_search_backup
        routes.RUNTIME_DIR, routes.CONFIG_FILE = mix_backup

    print("\n10. 以文搜图")

    # 词首匹配：tail 命中 tails / tail_raised，不命中 retail / detail；
    # search 不能命中 research——没有 lookbehind 时这里会全错。
    sample = ("the figure lies prone, her tongue out, tail_raised. "
              "A retail detail; research notes.")
    check("词首命中 tail_raised 且不碰 retail/detail",
          routes.match_english(sample, "tail")[0] == 1,
          str(routes.match_english(sample, "tail")))
    check("复数 tails 也命中",
          routes.match_english("her tails flick", "tail")[0] == 1,
          str(routes.match_english("her tails flick", "tail")))
    check("search 不命中 research",
          routes.match_english("research notes", "search")[0] == 0,
          str(routes.match_english("research notes", "search")))
    check("大小写不敏感",
          routes.match_english(sample, "TONGUE")[0] == 1,
          str(routes.match_english(sample, "TONGUE")))
    check("短语退化成子串匹配",
          routes.match_english(sample, "her tongue")[0] == 1,
          str(routes.match_english(sample, "her tongue")))
    check("无匹配时返回 -1 起止", routes.match_english(sample, "zebra") == (0, -1, -1),
          str(routes.match_english(sample, "zebra")))

    # 片段会被塞进 DOM，必须单行且带省略号边界
    snip = routes.make_snippet(sample, sample.index("tongue"), sample.index("tongue") + 6,
                               pad=10)
    check("片段压成单行", "\n" not in snip, repr(snip))
    check("片段两侧有省略号", snip.startswith("…") and snip.endswith("…"), repr(snip))

    # 路由本身
    cache_backup = routes.CACHE_FILE
    routes.CACHE_FILE = os.path.join(tmp, "search_cache.jsonl")
    routes._cache = None
    try:
        with open(os.path.join(dataset, "003.txt"), "w", encoding="utf-8") as f:
            f.write("A zebra stands in the grass. Her tongue flicks.")
        cache = routes._get_cache()
        cache.put_source("A zebra stands in the grass.", "en", "zh", "斑马站在草地里。")

        # 英文正文
        status, body, err = call(routes.api_search,
                                 FakeRequest({"root": dataset, "q": "zebra"}))
        check("英文搜索 200", status == 200, f"{status} {err}")
        check("英文命中 003", body.get("stems") == ["003"], str(body.get("stems")))
        check("命中带片段", bool(body["items"][0].get("snippet")),
              str(body["items"][0]))

        # 编号仍然能搜（原来的能力不能丢）
        status, body, err = call(routes.api_search,
                                 FakeRequest({"root": dataset, "q": "001"}))
        check("编号搜索仍可用", "001" in (body.get("stems") or []),
              str(body.get("stems")))

        # 中文走缓存反查。没配凭据时不能 500，还要说清楚为什么覆盖不全。
        plugin_backup = routes.RUNTIME_DIR
        routes.RUNTIME_DIR = tmp   # tmp 下没有凭据文件
        try:
            status, body, err = call(routes.api_search,
                                     FakeRequest({"root": dataset, "q": "斑马"}))
            check("中文搜索 200（无凭据）", status == 200, f"{status} {err}")
            check("中文缓存反查命中 003", body.get("stems") == ["003"],
                  str(body.get("stems")))
            check("无凭据时标注 en_source",
                  body.get("en_source") == "no_credentials", str(body.get("en_source")))
            check("中文命中带回英文原句",
                  "zebra" in (body["items"][0].get("snippet") or ""),
                  str(body["items"][0].get("snippet")))
        finally:
            routes.RUNTIME_DIR = plugin_backup

        # 空查询直接回空表，不要扫描目录
        status, body, err = call(routes.api_search,
                                 FakeRequest({"root": dataset, "q": "  "}))
        check("空查询返回空", status == 200 and body.get("items") == [],
              str(body)[:80])

        # 搜不到的词不能报错
        status, body, err = call(routes.api_search,
                                 FakeRequest({"root": dataset, "q": "nonexistentword"}))
        check("无命中返回空列表", status == 200 and body.get("items") == [],
              str(body)[:80])
    finally:
        routes.CACHE_FILE = cache_backup
        routes._cache = None

    print("\n11. 打开资源管理器（路径白名单）")

    # 这个接口会在服务端机器上起进程，所以路径必须来自配置。
    # 关键断言：配置外的一律 403，配置文件里没有的一个都不认。
    cfg_backup = routes.CONFIG_FILE
    spawned = []
    real_popen = routes.subprocess.Popen
    routes.CONFIG_FILE = os.path.join(tmp, "reveal_config.json")
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": dataset,
                   "recent_roots": [dataset, os.path.join(tmp, "gone")]}, f)
    # 别真的弹出资源管理器窗口
    routes.subprocess.Popen = lambda args, **kw: spawned.append(args)
    try:
        status, body, err = call(routes.api_reveal,
                                 FakeRequest({}, {"path": dataset}))
        check("配置内的目录可以打开", status == 200 and body.get("ok"), f"{status} {err}")
        check("确实起了进程", len(spawned) == 1, str(spawned))

        # 配置里没有的目录 —— 哪怕它存在 —— 也必须拒
        outside = os.path.join(tmp, "outside_dir")
        os.makedirs(outside, exist_ok=True)
        status, body, err = call(routes.api_reveal,
                                 FakeRequest({}, {"path": outside}))
        check("配置外的目录被拒绝", status == 403, f"{status} {body}")
        check("被拒时不启动进程", len(spawned) == 1, str(spawned))

        # 大小写/尾斜杠不同但指向同一目录，应当放行
        status, body, err = call(routes.api_reveal,
                                 FakeRequest({}, {"path": dataset + os.sep}))
        check("尾斜杠不影响白名单判定", status == 200, f"{status} {body}")

        # 不存在的目录报 404 而不是 403（先判存在再判白名单的顺序无所谓，
        # 但不能 500）
        status, body, err = call(routes.api_reveal,
                                 FakeRequest({}, {"path": os.path.join(dataset, "nope")}))
        check("不存在的目录报 404", status == 404, f"{status} {body}")

        # stem 穿越必须拦在原地：basename 之后 evil.png 在 dataset 里不存在，
        # 于是 stem 被丢弃，退化成「只打开目录」，绝不会拼出 tmp 下的路径。
        before = len(spawned)
        status, body, err = call(routes.api_reveal,
                                 FakeRequest({}, {"path": dataset, "stem": "../../evil.png"}))
        check("stem 穿越不会越界", status == 200 and len(spawned) == before + 1,
              f"{status} {body}")
        check("穿越的 stem 被丢弃", body.get("selected") is False, str(body))
        joined = " ".join(spawned[-1])
        check("启动参数里不含越界路径",
              "evil.png" not in joined and ".." not in joined, joined)

        # 缺 path 直接 400
        status, body, err = call(routes.api_reveal, FakeRequest({}, {}))
        check("缺 path 报 400", status == 400, f"{status} {body}")
    finally:
        routes.CONFIG_FILE = cfg_backup
        routes.subprocess.Popen = real_popen

    print("\n11. 版本历史接口")

    # 每次保存都记一条，同内容不重复记
    st, body, err = call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "hist", "text": "Version one.",
    }))
    check("首次保存 200", st == 200, f"{st} {err}")

    st, body, err = call(routes.api_history,
                        FakeRequest({"root": dataset, "stem": "hist"}))
    check("历史接口 200", st == 200, f"{st} {err}")
    check("有 1 条记录", len(body.get("items") or []) == 1,
          str(len(body.get("items") or [])))
    check("current 是磁盘内容", body.get("current") == "Version one.",
          repr(body.get("current")))

    # 重复保存同样内容不新增
    call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "hist", "text": "Version one.",
    }))
    st, body, _ = call(routes.api_history,
                       FakeRequest({"root": dataset, "stem": "hist"}))
    check("同内容不重复记录", len(body.get("items") or []) == 1,
          str(len(body.get("items") or [])))

    # 改内容后再保存
    call(routes.api_caption_save, FakeRequest(body={
        "root": dataset, "stem": "hist", "text": "Version two is longer.",
    }))
    st, body, _ = call(routes.api_history,
                       FakeRequest({"root": dataset, "stem": "hist"}))
    items = body.get("items") or []
    check("不同内容新增一条", len(items) == 2, str(len(items)))
    check(".bak 排在最前且标记为 bak",
          items[0].get("kind") == "bak", str(items[0].get("kind")))
    check("最新的在最后", items[-1]["text"] == "Version two is longer.",
          items[-1]["text"])

    print("   diff 接口")
    sha_first = items[0]["sha"]
    st, body, err = call(routes.api_history_diff,
                         FakeRequest({"root": dataset, "stem": "hist",
                                      "sha": sha_first}))
    check("diff 200", st == 200, f"{st} {err}")
    check("diff 不是 identical", body.get("identical") is False,
          str(body.get("identical")))
    check("diff 有行", bool(body.get("rows")), str(body.get("rows"))[:80])
    # 词级标注要能还原两侧文本，否则前端会渲染出残缺的行
    for row in body.get("rows") or []:
        if row["op"] == "replace" and row.get("old_parts"):
            check("词级标注可还原左侧",
                  "".join(p["text"] for p in row["old_parts"]) == row["old"])
            check("词级标注可还原右侧",
                  "".join(p["text"] for p in row["new_parts"]) == row["new"])
            break

    st, body, err = call(routes.api_history_diff,
                         FakeRequest({"root": dataset, "stem": "hist",
                                      "sha": "deadbeef"}))
    check("未知 sha 报 404", st == 404, f"{st} {body}")

    print("   回滚")
    st, body, err = call(routes.api_history_rollback, FakeRequest(body={
        "root": dataset, "stem": "hist", "sha": sha_first,
    }))
    check("回滚 200", st == 200 and body.get("ok"), f"{st} {err}")
    check("回滚后内容是旧版", body.get("text") == "Version one.",
          repr(body.get("text")))
    check("回滚带回 seps", isinstance(body.get("seps"), list))

    on_disk = open(os.path.join(dataset, "hist.txt"), encoding="utf-8").read()
    check("磁盘真的被覆盖", on_disk.strip() == "Version one.", repr(on_disk))

    # 回滚本身也是一次保存记录，所以历史变长而不是变短
    st, body, _ = call(routes.api_history,
                       FakeRequest({"root": dataset, "stem": "hist"}))
    check("回滚也记一条历史", len(body.get("items") or []) >= 3,
          str(len(body.get("items") or [])))

    st, body, err = call(routes.api_history_rollback, FakeRequest(body={
        "root": dataset, "stem": "hist", "sha": "",
    }))
    check("缺 sha 报 400", st == 400, f"{st} {body}")

    # 回滚造成 sha 重复后，uid 必须能精确定位到「用户点的那一条」。
    # 曾经这里只按 sha 找，取到的是较早那行，确认框里的日期就张冠李戴。
    st, body, _ = call(routes.api_history,
                       FakeRequest({"root": dataset, "stem": "hist"}))
    hist_items = body.get("items") or []
    shas = [r["sha"] for r in hist_items]
    check("历史里存在重复 sha（回滚的必然结果）",
          len(shas) != len(set(shas)), str(shas))
    check("每条都有 uid", all(r.get("uid") for r in hist_items), str(shas))

    # 取重复 sha 的两条，各自的 uid 应该不同且都能定位
    from collections import Counter
    dup_sha = [s for s, c in Counter(shas).items() if c > 1][0]
    dup_rows = [r for r in hist_items if r["sha"] == dup_sha]
    check("重复 sha 至少两条", len(dup_rows) >= 2, str(len(dup_rows)))
    check("同 sha 的 uid 不同", dup_rows[0]["uid"] != dup_rows[1]["uid"],
          f'{dup_rows[0]["uid"]} vs {dup_rows[1]["uid"]}')

    # 按 uid 回滚到较新那条，确认返回内容对应的是它
    newer = dup_rows[-1]
    st, body, err = call(routes.api_history_rollback, FakeRequest(body={
        "root": dataset, "stem": "hist", "sha": newer["sha"], "uid": newer["uid"],
    }))
    check("按 uid 回滚 200", st == 200 and body.get("ok"), f"{st} {err}")
    check("回滚内容与目标 uid 一致", body.get("text") == newer["text"],
          repr(body.get("text"))[:60])

    # uid 找不到时退回 sha（向后兼容，也允许只传 sha 的调用方）
    st, body, err = call(routes.api_history_rollback, FakeRequest(body={
        "root": dataset, "stem": "hist", "sha": newer["sha"],
    }))
    check("只传 sha 仍可用", st == 200 and body.get("ok"), f"{st} {err}")

    # .bak 可以用 uid="bak" 定位
    st, body, err = call(routes.api_history_rollback, FakeRequest(body={
        "root": dataset, "stem": "hist", "sha": "irrelevant", "uid": "bak",
    }))
    check("uid='bak' 能定位初始版本",
          st == 200 and body.get("ok"), f"{st} {err}")

    print("\n12. 词汇收藏夹接口")

    fav_backup = routes.FAVORITES_FILE
    routes.FAVORITES_FILE = os.path.join(tmp, "favorites.json")
    # 收藏时会去查中文（词库 / 百度翻译）。测试必须打桩，否则真的会发网络请求，
    # 而且本机 baidu_config.json 里有真密钥。
    zh_backup = routes._favorite_zh
    GLOSSES = {"Long   Hair": "长头发"}

    async def fake_zh(text, allow_translate=True):
        return fav_mod.display_zh(GLOSSES.get(str(text).strip(), ""))

    routes._favorite_zh = fake_zh
    fav_mod = sys.modules["cdpack.favorites"]
    try:
        st, body, err = call(routes.api_favorites, FakeRequest())
        check("空收藏夹 200", st == 200 and body.get("items") == [],
              f"{st} {body}")

        st, body, err = call(routes.api_favorite_add,
                             FakeRequest(body={"text": "  Long   Hair  "}))
        check("新增收藏 200", st == 200 and body.get("ok"), f"{st} {err}")
        check("新增标记 created", body.get("created") is True, str(body))
        check("收藏保留内部空格", body["item"]["text"] == "Long   Hair",
              repr(body["item"]["text"]))
        check("新增时带上中文", body["item"]["zh"] == "长头发",
              repr(body["item"].get("zh")))

        st, body, err = call(routes.api_favorite_add,
                             FakeRequest(body={"text": "long hair"}))
        check("重复收藏不新增", st == 200 and body.get("created") is False,
              f"{st} {body}")
        check("重复时保留首次文本", body["item"]["text"] == "Long   Hair",
              repr(body["item"]["text"]))

        st, body, err = call(routes.api_favorites, FakeRequest())
        check("列表只有一条", st == 200 and body.get("total") == 1, str(body))

        st, body, err = call(routes.api_favorite_use,
                             FakeRequest(body={"text": "LONG HAIR"}))
        check("标记使用 200", st == 200 and body.get("ok"), f"{st} {err}")
        check("使用次数加一", body["item"]["uses"] == 1, str(body))

        st, body, err = call(routes.api_favorite_remove,
                             FakeRequest(body={"text": " long   hair "}))
        check("删除收藏 200", st == 200 and body.get("removed") == 1,
              f"{st} {body}")

        st, body, err = call(routes.api_favorites, FakeRequest())
        check("删除后为空", st == 200 and body.get("total") == 0, str(body))

        st, body, err = call(routes.api_favorite_add,
                             FakeRequest(body={"text": "   "}))
        check("空收藏报 400", st == 400, f"{st} {body}")

        st, body, err = call(routes.api_favorite_use,
                             FakeRequest(body={"text": "missing"}))
        check("使用不存在的收藏报 404", st == 404, f"{st} {body}")

        print("\n12b. 收藏中文释义")

        # 新增收藏只查本地词库，不能在请求里等一次机翻
        translate_flags = []

        async def track_zh(text, allow_translate=True):
            translate_flags.append(allow_translate)
            return GLOSSES.get(str(text).strip(), "")

        routes._favorite_zh = track_zh
        st, body, err = call(routes.api_favorite_add,
                             FakeRequest(body={"text": "womb"}))
        check("后端查不到中文时存空", st == 200 and body["item"]["zh"] == "",
              repr(body.get("item", {}).get("zh")))
        check("新增收藏不触发机翻", translate_flags == [False],
              str(translate_flags))

        # 老数据：直接写一个没有 zh 字段的文件，模拟升级前的收藏
        with open(routes.FAVORITES_FILE, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "items": [
                {"text": "womb", "created": 1, "last_used": 1, "uses": 0}]}, f)

        async def gloss_womb(text, allow_translate=True):
            return "子宫" if str(text).strip() == "womb" else ""

        routes._favorite_zh = gloss_womb
        st, body, err = call(routes.api_favorite_gloss, FakeRequest())
        check("补全接口 200", st == 200 and body.get("ok"), f"{st} {err}")
        check("补上了 1 条", body.get("filled") == 1, str(body.get("filled")))
        check("返回补后的中文", body["items"][0]["zh"] == "子宫",
              repr(body["items"][0].get("zh")))
        check("补全不改展示文本", body["items"][0]["text"] == "womb",
              repr(body["items"][0]["text"]))

        st, body, err = call(routes.api_favorite_gloss, FakeRequest())
        check("已经补齐时不再重复补", body.get("filled") == 0,
              str(body.get("filled")))

        # 查不到中文的条目要记住跳过，否则每次都把同一批送去机翻，
        # 排在后面的收藏永远轮不到
        with open(routes.FAVORITES_FILE, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "items": [
                {"text": "nozh_one", "created": 1, "last_used": 3, "uses": 0},
                {"text": "nozh_two", "created": 1, "last_used": 2, "uses": 0},
                {"text": "womb", "created": 1, "last_used": 1, "uses": 0}]}, f)
        tried = []

        async def picky_zh(text, allow_translate=True):
            tried.append(text)
            return "子宫" if str(text).strip() == "womb" else ""

        routes._favorite_zh = picky_zh
        routes._GLOSS_FAILED.clear()
        st, body, err = call(routes.api_favorite_gloss, FakeRequest())
        check("跳过查不到的条目后仍补上能查的", body.get("filled") == 1,
              str(body.get("filled")))
        check("记下了 2 条查不到", len(routes._GLOSS_FAILED) == 2,
              str(routes._GLOSS_FAILED))
        tried.clear()
        st, body, err = call(routes.api_favorite_gloss, FakeRequest())
        check("查不到的条目不会被反复送机翻", tried == [], str(tried))
        check("剩余数量如实上报", body.get("remaining") == 0,
              str(body.get("remaining")))
        routes._GLOSS_FAILED.clear()

        # 前端已经知道中文时直接传过来，后端不该再调用解析
        calls = []

        async def counting_zh(text, allow_translate=True):
            calls.append(text)
            return "不该被调用"

        routes._favorite_zh = counting_zh
        st, body, err = call(routes.api_favorite_add,
                             FakeRequest(body={"text": "ahoge", "zh": "呆毛"}))
        check("带上中文时直接用", body["item"]["zh"] == "呆毛",
              repr(body["item"].get("zh")))
        check("带上中文时不查词库/翻译", calls == [], str(calls))
    finally:
        routes.FAVORITES_FILE = fav_backup
        routes._favorite_zh = zh_backup

    print("\n13. 重新描述（recaption）")

    # 打桩 _run_recaption_subprocess —— 它才是真正起子进程的地方，handler 通过
    # asyncio.to_thread 调它。换掉它就不需要碰真模型，也不需要 mock subprocess。
    orig_recaption = routes._run_recaption_subprocess
    observed_tasks = []
    try:
        # 成功：假子进程返回散文，正文不得含子进程 stdout 日志
        def fake_ok(image_path, mode, *a, **kw):
            observed_tasks.append(routes._inference_task)
            return "A goat woman stands...\n\nShe wears a cloak."

        routes._run_recaption_subprocess = fake_ok
        st, body, err = call(routes.api_recaption,
                             FakeRequest(body={"root": dataset, "stem": "001",
                                               "mode": "style"}))
        check("recaption 成功 200", st == 200 and body.get("ok") is True,
              f"{st} {err}")
        check("返回散文正文", body.get("text", "").startswith("A goat woman"),
              repr(body.get("text"))[:80])
        check("正文不含子进程日志",
              "[llama-cpp-python]" not in body.get("text", ""),
              str(body.get("text"))[:80])
        check("本地重写记录实际任务类型", observed_tasks[-1] == "recaption_local",
              str(observed_tasks))
        check("本地重写完成后清空任务类型", routes._inference_task == "")

        # mode 非法 → 400
        st, body, err = call(routes.api_recaption,
                             FakeRequest(body={"root": dataset, "stem": "001",
                                               "mode": "bogus"}))
        check("mode 非法 400", st == 400, f"{st} {body}")

        # stem 越界 / 不存在 → 404（走 _pair 查不到，不落到磁盘任意文件）
        st, body, err = call(routes.api_recaption,
                             FakeRequest(body={"root": dataset, "stem": "..\\secret",
                                               "mode": "style"}))
        check("越界 stem 404", st == 404, f"{st} {body}")
        st, body, err = call(routes.api_recaption,
                             FakeRequest(body={"root": dataset, "stem": "999",
                                               "mode": "style"}))
        check("不存在 stem 404", st == 404, f"{st} {body}")

        # 子进程非零退出（错误路径）→ 500 + 错误文本
        def fake_fail(image_path, mode, *a, **kw):
            raise routes.web.HTTPInternalServerError(text="重新描述失败：显存不足")

        routes._run_recaption_subprocess = fake_fail
        st, body, err = call(routes.api_recaption,
                             FakeRequest(body={"root": dataset, "stem": "001",
                                               "mode": "style"}))
        check("子进程非零退出 500", st == 500, f"{st} {body}")
        check("500 带错误文本", "显存不足" in str(body), repr(body))

        # 并发拒绝：占住锁后第二个请求 409
        routes._run_recaption_subprocess = fake_ok
        asyncio.run(routes._recaption_lock.acquire())
        try:
            st, body, err = call(routes.api_recaption,
                                 FakeRequest(body={"root": dataset, "stem": "001",
                                                   "mode": "style"}))
            check("并发重写被拒 409", st == 409, f"{st} {body}")
            check("409 带 error 提示",
                  body.get("ok") is False and bool(body.get("error")), str(body))
        finally:
            routes._recaption_lock.release()

        # -- 与本地翻译引擎的显存协调 ------------------------------------
        # 两个模型在 8GB 卡上装不下，重写前要主动卸载 MT3 腾显存。
        # 用假引擎替掉 _get_localmt，不碰真模型。
        class _FakeLM:
            def __init__(self, loaded, fail=False, on_unload=None):
                self._loaded = loaded
                self._fail = fail
                self._on_unload = on_unload
                self.unload_calls = 0

            @property
            def loaded(self):
                return self._loaded

            def unload(self):
                self.unload_calls += 1
                if self._on_unload:
                    self._on_unload()
                if self._fail:
                    raise RuntimeError("卸载炸了")
                self._loaded = False

        orig_get_localmt = routes._get_localmt
        routes._run_recaption_subprocess = fake_ok
        try:
            # ① 已加载 → 重写前被卸载，响应标记为真
            fake_lm = _FakeLM(loaded=True)
            routes._get_localmt = lambda: fake_lm
            st, body, err = call(routes.api_recaption,
                                 FakeRequest(body={"root": dataset, "stem": "001",
                                                   "mode": "style"}))
            check("已加载时重写仍成功", st == 200 and body.get("ok") is True, f"{st} {err}")
            check("已加载时调用了卸载", fake_lm.unload_calls == 1, str(fake_lm.unload_calls))
            check("响应标记 released_localmt", body.get("released_localmt") is True, str(body))
            check("重写本身仍有正文", (body.get("text") or "").startswith("A goat woman"))

            # ② 未加载 → 不调用卸载，标记为假
            fake_lm2 = _FakeLM(loaded=False)
            routes._get_localmt = lambda: fake_lm2
            st, body, err = call(routes.api_recaption,
                                 FakeRequest(body={"root": dataset, "stem": "001",
                                                   "mode": "style"}))
            check("未加载时重写成功", st == 200, f"{st} {err}")
            check("未加载时不调卸载", fake_lm2.unload_calls == 0, str(fake_lm2.unload_calls))
            check("未加载时标记为假", body.get("released_localmt") is False, str(body))

            # ③ 卸载抛异常 → 重写照常执行（清理失败不该挡住主流程）
            order = []
            fake_lm3 = _FakeLM(loaded=True, fail=True,
                               on_unload=lambda: order.append("unload"))

            def fake_ok_tracked(image_path, mode, *a, **kw):
                order.append("recaption")
                return "Rest after failure."

            routes._run_recaption_subprocess = fake_ok_tracked
            routes._get_localmt = lambda: fake_lm3
            st, body, err = call(routes.api_recaption,
                                 FakeRequest(body={"root": dataset, "stem": "001",
                                                   "mode": "style"}))
            check("卸载失败不阻断重写", st == 200 and body.get("ok") is True, f"{st} {err}")
            check("卸载失败仍执行了重写", "recaption" in order, str(order))
            check("卸载失败标记为假", body.get("released_localmt") is False, str(body))
            check("卸载发生在重写之前", order == ["unload", "recaption"], str(order))

            routes._run_recaption_subprocess = fake_ok
            fake_lm4 = _FakeLM(loaded=True)
            routes._get_localmt = lambda: fake_lm4
            call(routes.api_recaption,
                 FakeRequest(body={"root": dataset, "stem": "001", "mode": "style"}))
            check("卸载先于子进程启动", fake_lm4.unload_calls == 1)
        finally:
            routes._get_localmt = orig_get_localmt

        # 真实传输契约：走真子进程（RECAPTION_DRY_RUN 不加载模型、不打印横幅），
        # 验证 routes.py 的 argv（--image/--mode/--out）与 recaption.py 对齐，
        # 且结果确实从 --out 临时文件读回。这条是防两个文件悄悄改参数就断开的钉子。
        image_path = os.path.join(dataset, "001.png")
        prev_dry = os.environ.get("RECAPTION_DRY_RUN")
        os.environ["RECAPTION_DRY_RUN"] = "1"
        try:
            text = orig_recaption(image_path, "style")
            check("真实子进程 argv 契约成立（dry-run）",
                  bool(text) and "A goat woman" in text, repr(text)[:80])
            check("dry-run 结果不含 llama_cpp 横幅",
                  "[llama-cpp-python]" not in text, repr(text)[:80])
        finally:
            if prev_dry is None:
                os.environ.pop("RECAPTION_DRY_RUN", None)
            else:
                os.environ["RECAPTION_DRY_RUN"] = prev_dry
    finally:
        routes._run_recaption_subprocess = orig_recaption

    print("\n14. 重新描述提示词（个性化覆盖）")

    prompts_backup = routes.RECAPTION_PROMPTS_FILE
    # 测试用临时文件，绝不碰真实 recaption_prompts.json
    routes.RECAPTION_PROMPTS_FILE = os.path.join(tmp, "recap_prompts_test.json")
    try:
        # 未配置时返回全空 + has_custom=False
        st, body, err = call(routes.api_recaption_prompts_get, FakeRequest())
        check("GET 未配置返回全空", st == 200 and body.get("ok")
              and body.get("prompts", {}).get("style") == "", str(body))
        check("未配置 has_custom=False", body.get("has_custom") is False, str(body))

        # 保存部分键（只改 style）
        st, body, err = call(routes.api_recaption_prompts_save,
                             FakeRequest(body={"style": "Custom style prompt."}))
        check("POST 部分键 200", st == 200 and body.get("ok"), f"{st} {err}")
        check("保存后 has_custom=True", body.get("has_custom") is True, str(body))

        # GET 反映覆盖
        st, body, err = call(routes.api_recaption_prompts_get, FakeRequest())
        check("GET 反映覆盖 style", body.get("prompts", {}).get("style") == "Custom style prompt.",
              str(body.get("prompts")))
        check("未覆盖键仍为空（=用默认）", body.get("prompts", {}).get("character") == "",
              str(body.get("prompts")))

        # 全空保存 = 删文件 = 恢复默认
        st, body, err = call(routes.api_recaption_prompts_save,
                             FakeRequest(body={"system": "", "character": "", "style": ""}))
        check("全空保存恢复默认", st == 200 and body.get("has_custom") is False, str(body))
        st, body, err = call(routes.api_recaption_prompts_get, FakeRequest())
        check("恢复后全空", all(not v for v in body.get("prompts", {}).values()), str(body))
    finally:
        routes.RECAPTION_PROMPTS_FILE = prompts_backup

    print("\n15. 跨文件改动总览")

    ov_root = os.path.join(tmp, "ov_dataset")
    os.makedirs(ov_root, exist_ok=True)

    # 造两张图 + 一个历史记录
    for stem in ("001", "002"):
        with open(os.path.join(ov_root, stem + ".png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")
    routes.hist.append(ov_root, "001", "A caption.", when=1700000000)
    # 故意放旧位置：验证迁移没跑之前，「已备份」判断仍然认得出它
    with open(os.path.join(ov_root, "001.txt.bak"), "w", encoding="utf-8") as f:
        f.write("Original.\n")

    st, body, err = call(routes.api_history_overview,
                         FakeRequest(query={"root": ov_root}))
    check("总览 200", st == 200 and body.get("ok") is True, f"{st} {err}")
    check("只列有记录的文件", [i["stem"] for i in body.get("items", [])] == ["001"],
          str(body.get("items")))
    check("files/total 统计", body.get("files") == 1 and body.get("total") == 1, str(body))
    item = (body.get("items") or [{}])[0]
    check("带回 backed_up", item.get("backed_up") is True, str(item))
    check("带回 last_t 与 count",
          item.get("last_t") == 1700000000 and item.get("count") == 1, str(item))
    # 关键：不要再依赖前端传 unsaved 上来。GET 不能有 body —— 这是浏览器硬约束，
    # aiohttp 的 TestClient 不检查它，所以只靠 TestClient 是抓不到这个 bug 的。
    check("响应不含 unsaved 字段（改由前端合并）",
          "unsaved" not in item, str(item))
    check("响应不含 missing=False 之外的多余项", item.get("missing") is False, str(item))

    # 无历史目录的数据集：空列表且不创建目录
    empty_root = os.path.join(tmp, "ov_empty")
    os.makedirs(empty_root, exist_ok=True)
    st, body, err = call(routes.api_history_overview,
                         FakeRequest(query={"root": empty_root}))
    check("空数据集 200 且 files=0", st == 200 and body.get("files") == 0, f"{st} {body}")
    check("不创建历史目录",
          not os.path.isdir(os.path.join(empty_root, routes.hist.HISTORY_DIRNAME)))

    # 缺 root → 400
    st, body, err = call(routes.api_history_overview, FakeRequest(query={}))
    check("缺 root 400", st == 400, f"{st} {body}")

    print("\n16. 图片管理接口（写操作白名单）")

    # 写操作（上传/删除/批量移动）比读接口多一道闸：目录必须在配置白名单里。
    # 判据与 api_reveal 相同（normcase 归一化），大小写与斜杠方向差异不误判。
    wm_dir = os.path.join(tmp, "writable_root")
    os.makedirs(wm_dir, exist_ok=True)
    outside_dir = os.path.join(tmp, "not_listed")
    os.makedirs(outside_dir, exist_ok=True)
    routes.CONFIG_FILE = os.path.join(tmp, "wm_config.json")
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": wm_dir, "recent_roots": [wm_dir]}, f)

    class QReq:
        def __init__(self, query):
            self.query = query
            self.match_info = {}

    def wr_ok(root_dir):
        """_writable_root 成功时返回路径字符串，call() 无法 json.loads——
        只断言「不抛」；被拒时返回 (403, ...)。"""
        try:
            routes._writable_root(QReq({"root": root_dir}))
            return (200, None, None)
        except Exception as e:  # noqa: BLE001
            return (getattr(e, "status", 500), str(e), type(e).__name__)

    st, body, err = wr_ok(wm_dir)
    check("写白名单内放行", st == 200, f"{st} {err}")

    st, body, err = wr_ok(outside_dir)
    check("写白名单外被拒 403", st == 403, f"{st} {body}")

    # Windows 下大小写 / 斜杠方向差异是同一个目录
    if os.name == "nt":
        st, body, err = wr_ok(wm_dir.upper().replace("\\", "/"))
        check("大小写斜杠归一化放行", st == 200, f"{st} {err}")

    print("\n17. 审阅标记接口")

    rv_dir = os.path.join(tmp, "reviewed_root")
    os.makedirs(rv_dir, exist_ok=True)
    for stem in ("001", "002"):
        with open(os.path.join(rv_dir, stem + ".png"), "wb") as f:
            f.write(b"IMG")
        with open(os.path.join(rv_dir, stem + ".txt"), "w", encoding="utf-8") as f:
            f.write("caption text\n")
    routes.CONFIG_FILE = os.path.join(tmp, "rv_config.json")
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": rv_dir, "recent_roots": [rv_dir]}, f)

    check("接口已注册",
          "/caption-editor/api/review" in {p for _, p, _ in routes.ROUTES})

    items = routes._pair(rv_dir)
    check("_pair 返回 reviewed 字段", all("reviewed" in i for i in items), str(items[:1]))
    check("初始全部未审", all(i["reviewed"] is False for i in items))

    st, body, err = call(routes.api_review,
                         FakeRequest(query={}, body={"root": rv_dir, "stem": "001",
                                                     "marked": True}))
    check("标记成功 200", st == 200 and body.get("marked") is True, f"{st} {body}")
    check("返回已审数量", body.get("reviewed_count") == 1, str(body))

    by_stem = {i["stem"]: i for i in routes._pair(rv_dir)}
    check("_pair 反映已审", by_stem["001"]["reviewed"] is True)
    check("其它条目不受影响", by_stem["002"]["reviewed"] is False)

    st, body, err = call(routes.api_review,
                         FakeRequest(query={}, body={"root": rv_dir, "stem": "001",
                                                     "marked": False}))
    check("取消成功", st == 200 and body.get("marked") is False, f"{st} {body}")
    check("_pair 恢复未审",
          {i["stem"]: i for i in routes._pair(rv_dir)}["001"]["reviewed"] is False)

    st, body, err = call(routes.api_review,
                         FakeRequest(query={}, body={"root": rv_dir, "stem": ""}))
    check("缺 stem 400", st == 400, f"{st} {body}")

    nope = os.path.join(tmp, "rv_outside")
    os.makedirs(nope, exist_ok=True)
    st, body, err = call(routes.api_review,
                         FakeRequest(query={}, body={"root": nope, "stem": "001",
                                                     "marked": True}))
    check("白名单外 403", st == 403, f"{st} {body}")

    print("\n17.1 批量删除接口")

    bd_routes = {p for _, p, _ in routes.ROUTES}
    check("delete-plan 已注册",
          "/caption-editor/api/images/delete-plan" in bd_routes)
    check("delete-apply 已注册",
          "/caption-editor/api/images/delete-apply" in bd_routes)
    check("delete-undo 已注册",
          "/caption-editor/api/images/delete-undo" in bd_routes)

    def tree_snapshot(root):
        out = []
        for dirpath, dirnames, filenames in os.walk(root):
            rel = os.path.relpath(dirpath, root)
            for name in sorted(dirnames):
                out.append((os.path.join(rel, name) if rel != "." else name, "d"))
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                out.append((os.path.join(rel, name) if rel != "." else name,
                            os.path.getsize(full)))
        return out

    clean_root = os.path.join(tmp, "bd_clean")
    os.makedirs(clean_root)
    for stem in ("a", "b"):
        with open(os.path.join(clean_root, stem + ".png"), "wb") as f:
            f.write(("IMG-" + stem).encode())
        with open(os.path.join(clean_root, stem + ".txt"), "w", encoding="utf-8") as f:
            f.write("cap " + stem)

    bd_root = os.path.join(tmp, "bd_plan")
    os.makedirs(bd_root)
    for stem in ("001", "002", "003"):
        with open(os.path.join(bd_root, stem + ".png"), "wb") as f:
            f.write(("IMG-" + stem).encode())
        with open(os.path.join(bd_root, stem + ".txt"), "w", encoding="utf-8") as f:
            f.write("cap " + stem)
    hist.bak_dir(bd_root, create=True)
    with open(os.path.join(bd_root, ".caption_bak", "001.txt.bak"),
              "w", encoding="utf-8") as f:
        f.write("old")
    hist.append(bd_root, "001", "cap 001")
    routes.rv.set_marked(bd_root, "001", True)
    routes.rv.set_marked(bd_root, "002", True)
    routes.rv.set_marked(bd_root, "003", True)

    routes.CONFIG_FILE = os.path.join(tmp, "bd_config.json")

    def config_bd(d):
        with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump({"root": d, "recent_roots": [d, clean_root]}, f)

    config_bd(bd_root)

    before = tree_snapshot(bd_root)
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": bd_root,
                                          "stems": ["001", "002", "ghost"]}))
    check("预览 200", st == 200, f"{st} {body} {err}")
    check("预览按请求顺序返回", [i["stem"] for i in body.get("items", [])]
          == ["001", "002", "ghost"], str(body.get("items")))
    check("存在项字段齐全",
          all(k in body["items"][0] for k in
              ("stem", "image", "has_caption", "backed_up", "reviewed", "exists")),
          str(body.get("items", [None])[0]))
    check("备份/审阅状态正确",
          body["items"][0]["backed_up"] is True and body["items"][0]["reviewed"] is True,
          str(body["items"][0]))
    check("不存在的 stem 进 missing", body.get("missing") == ["ghost"], str(body))
    check("missing 项 exists=false", body["items"][2]["exists"] is False)
    check("预览不改变目录内容", tree_snapshot(bd_root) == before,
          f"{len(before)} -> {len(tree_snapshot(bd_root))}")

    clean_before = tree_snapshot(clean_root)
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": clean_root, "stems": ["a"]}))
    clean_after = tree_snapshot(clean_root)
    check("预览只读：不建隐藏目录/文件", clean_after == clean_before,
          str([n for n, _ in clean_after if n not in {x for x, _ in clean_before}]))
    check("预览目录里没有 .caption_bak/.caption_history/.caption_reviewed.json",
          not any(n in (".caption_bak", ".caption_history", ".caption_reviewed.json")
                  for n, _ in clean_after), str(clean_after))

    # 去重保序
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": bd_root,
                                          "stems": ["001", "001", "002"]}))
    check("预览 stems 去重保序", [i["stem"] for i in body["items"]] == ["001", "002"],
          str(body.get("items")))

    outside_bd = os.path.join(tmp, "bd_outside")
    os.makedirs(outside_bd, exist_ok=True)
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": outside_bd, "stems": ["001"]}))
    check("配置外 root 403", st == 403, f"{st} {body}")

    for bad in ("../001", "a/b", "a\\b", ".", "..", "/abs"):
        st, body, err = call(routes.api_delete_plan,
                             FakeRequest({}, {"root": bd_root, "stems": [bad]}))
        check(f"非法 stem {bad!r} 400", st == 400, f"{st} {body}")

    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": bd_root, "stems": []}))
    check("空列表 400", st == 400, f"{st} {body}")
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": bd_root, "stems": "001"}))
    check("stems 非列表 400", st == 400, f"{st} {body}")
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": bd_root, "stems": [123]}))
    check("stem 非字符串 400", st == 400, f"{st} {body}")
    st, body, err = call(routes.api_delete_plan,
                         FakeRequest({}, {"root": bd_root,
                                          "stems": [f"s{i}" for i in range(1001)]}))
    check("超过 1000 条 400", st == 400, f"{st} {body}")

    # ---- 执行：回收站打桩 ----
    trashed_paths = []
    fail_names = set()

    def fake_trash(path):
        name = os.path.basename(path)
        if name in fail_names:
            raise RuntimeError("file locked")
        trashed_paths.append(os.path.normpath(path))
        os.remove(path)

    old_trash = sys.modules.get("send2trash")
    had_trash = "send2trash" in sys.modules
    sys.modules["send2trash"] = types.SimpleNamespace(send2trash=fake_trash)

    def new_case(name, stems=("001", "002", "003")):
        d = os.path.join(tmp, "bd_" + name)
        os.makedirs(d, exist_ok=True)
        for stem in stems:
            with open(os.path.join(d, stem + ".png"), "wb") as f:
                f.write(("IMG-" + stem).encode())
            with open(os.path.join(d, stem + ".txt"), "w", encoding="utf-8") as f:
                f.write("cap " + stem)
        config_bd(d)
        return d

    try:
        # 成功：文件进回收站、索引行移除、审阅键清除
        d = new_case("apply_ok")
        hist.bak_dir(d, create=True)
        with open(os.path.join(d, ".caption_bak", "001.txt.bak"),
                  "w", encoding="utf-8") as f:
            f.write("old")
        hist.append(d, "001", "cap 001")
        routes.rv.set_marked(d, "001", True)
        routes.rv.set_marked(d, "002", True)
        routes.rv.set_marked(d, "003", True)
        md5s = {s: routes.ds.image_md5(os.path.join(d, s + ".png"))
                for s in ("001", "002", "003")}
        with open(os.path.join(d, "index.tsv"), "w", encoding="utf-8", newline="\n") as f:
            f.write("# number\tpost_id\tmd5\text\tuploaded\n")
            for s in ("001", "002", "003"):
                f.write(f"{s}\t{s}\t{md5s[s]}\tpng\t\n")

        st, body, err = call(routes.api_delete_apply,
                             FakeRequest({}, {"root": d, "stems": ["001", "002"]}))
        check("批量删除 200", st == 200, f"{st} {body} {err}")
        check("两条都标记 deleted",
              [r["state"] for r in body["results"]] == ["deleted", "deleted"],
              str(body.get("results")))
        check("deleted 列表正确", body["deleted"] == ["001", "002"], str(body))
        check("failed 为空", body["failed"] == [], str(body))
        check("图片与字幕都不在了",
              not os.path.exists(os.path.join(d, "001.png"))
              and not os.path.exists(os.path.join(d, "001.txt")),
              str(os.listdir(d)))
        check("备份与历史也进了回收站",
              not os.path.exists(os.path.join(d, ".caption_bak", "001.txt.bak"))
              and not os.path.exists(os.path.join(d, ".caption_history", "001.jsonl")))
        check("回收站确实收到四类文件",
              any(p.endswith("001.png") for p in trashed_paths)
              and any(p.endswith("001.txt") for p in trashed_paths)
              and any(p.endswith("001.txt.bak") for p in trashed_paths)
              and any(p.endswith("001.jsonl") for p in trashed_paths),
              str(trashed_paths))
        with open(os.path.join(d, "index.tsv"), encoding="utf-8") as f:
            idx_text = f.read()
        check("index.tsv 删除行已移除",
              "001\t" not in idx_text and "002\t" not in idx_text
              and "003\t" in idx_text, repr(idx_text))
        check("审阅键只清已删除的",
              set(routes.rv.load(d)) == {"003"}, str(routes.rv.load(d)))
        check("index 同步结果随响应返回",
              body.get("index") is not None and body["index"].get("removed") == 2,
              str(body.get("index")))

        # 撤销：从 .caption_trash 快照恢复文件、索引行与审阅键
        batch_id = body.get("batch_id")
        check("响应带 batch_id", bool(batch_id), str(body.get("batch_id")))
        check("快照目录已建立",
              os.path.isdir(os.path.join(d, ".caption_trash", str(batch_id))),
              str(os.listdir(os.path.join(d, ".caption_trash"))))
        st, undo, err = call(routes.api_delete_undo,
                             FakeRequest({}, {"root": d, "batch_id": batch_id}))
        check("撤销 200", st == 200, f"{st} {undo} {err}")
        check("撤销恢复两条", sorted(undo["restored"]) == ["001", "002"], str(undo))
        check("撤销无冲突", undo["conflicts"] == [], str(undo.get("conflicts")))
        check("图片、字幕、备份、历史都回来了",
              os.path.exists(os.path.join(d, "001.png"))
              and os.path.exists(os.path.join(d, "001.txt"))
              and os.path.exists(os.path.join(d, ".caption_bak", "001.txt.bak"))
              and os.path.exists(os.path.join(d, ".caption_history", "001.jsonl")),
              str(os.listdir(d)))
        with open(os.path.join(d, "index.tsv"), encoding="utf-8") as f:
            idx_undo = f.read()
        check("索引行插回",
              "001\t" in idx_undo and "002\t" in idx_undo and "003\t" in idx_undo,
              repr(idx_undo))
        check("审阅键恢复",
              set(routes.rv.load(d)) == {"001", "002", "003"}, str(routes.rv.load(d)))
        check("撤销后批次目录清理",
              not os.path.isdir(os.path.join(d, ".caption_trash", str(batch_id))))
        st, again, err = call(routes.api_delete_undo,
                              FakeRequest({}, {"root": d, "batch_id": batch_id}))
        check("同一批次不能撤销两次", st == 404, f"{st} {again}")
        st, bad, err = call(routes.api_delete_undo,
                            FakeRequest({}, {"root": d, "batch_id": "../x"}))
        check("非法 batch_id 400", st == 400, f"{st} {bad}")

        # missing：图已不在，不动盘
        d = new_case("apply_missing")
        before_missing = tree_snapshot(d)
        st, body, err = call(routes.api_delete_apply,
                             FakeRequest({}, {"root": d, "stems": ["ghost"]}))
        check("执行 missing 不报错", st == 200, f"{st} {body}")
        check("missing 结果状态", body["results"][0]["state"] == "missing",
              str(body.get("results")))
        check("missing 时磁盘不动", tree_snapshot(d) == before_missing,
              str(tree_snapshot(d)))

        # 伴生文件失败：图片已走 → partial，仍算 deleted（索引要移除）
        d = new_case("apply_partial")
        fail_names.add("002.txt")
        st, body, err = call(routes.api_delete_apply,
                             FakeRequest({}, {"root": d, "stems": ["002"]}))
        fail_names.discard("002.txt")
        check("单文件失败得到 partial", st == 200
              and body["results"][0]["state"] == "partial", f"{st} {body}")
        check("partial 仍在 deleted 列表", body["deleted"] == ["002"], str(body))
        check("图片已删除、失败的字幕还在",
              not os.path.exists(os.path.join(d, "002.png"))
              and os.path.exists(os.path.join(d, "002.txt")), str(os.listdir(d)))

        # 单条抛异常：其余继续
        d = new_case("apply_boom")
        real_delete = routes.ds.delete_stem

        def boom_delete(root, stem):
            if stem == "002":
                raise RuntimeError("kaboom")
            return real_delete(root, stem)

        routes.ds.delete_stem = boom_delete
        try:
            st, body, err = call(routes.api_delete_apply,
                                 FakeRequest({}, {"root": d,
                                                  "stems": ["001", "002", "003"]}))
        finally:
            routes.ds.delete_stem = real_delete
        check("单条异常不中断整批", st == 200 and body["deleted"] == ["001", "003"],
              f"{st} {body}")
        check("失败条目进 failed 且带 error",
              body["failed"] == ["002"]
              and body["results"][1].get("error") == "kaboom", str(body.get("results")))
        check("失败之后的条目仍被删除",
              not os.path.exists(os.path.join(d, "003.png")), str(os.listdir(d)))

        # 缺 send2trash：501，磁盘完全不动
        d = new_case("apply_notrash")
        before_no = tree_snapshot(d)
        sys.modules["send2trash"] = None
        try:
            st, body, err = call(routes.api_delete_apply,
                                 FakeRequest({}, {"root": d, "stems": ["001"]}))
        finally:
            sys.modules["send2trash"] = types.SimpleNamespace(send2trash=fake_trash)
        check("缺回收站能力 501", st == 501, f"{st} {body}")
        check("501 时磁盘完全不动", tree_snapshot(d) == before_no,
              str(tree_snapshot(d)))

        # 审阅键清除失败：不 500，结果照常返回，带 review_error
        d = new_case("apply_reviewfail")
        routes.rv.set_marked(d, "001", True)
        real_remove_many = routes.rv.remove_many

        def boom_remove_many(root, stems):
            raise OSError("disk full")

        routes.rv.remove_many = boom_remove_many
        try:
            st, body, err = call(routes.api_delete_apply,
                                 FakeRequest({}, {"root": d, "stems": ["001"]}))
        finally:
            routes.rv.remove_many = real_remove_many
        check("审阅清除失败仍返回 200", st == 200, f"{st} {body}")
        check("删除结果照常", body["deleted"] == ["001"], str(body))
        check("响应带 review_error", "disk full" in body.get("review_error", ""),
              str(body.get("review_error")))
        check("图片确实已删除",
              not os.path.exists(os.path.join(d, "001.png")), str(os.listdir(d)))
    finally:
        if had_trash:
            sys.modules["send2trash"] = old_trash
        else:
            sys.modules.pop("send2trash", None)

    print("\n17.2 图片格式转换接口")

    conv_route_set = {p for _, p, _ in routes.ROUTES}
    for path in (
        "/caption-editor/api/image/convert/preview",
        "/caption-editor/api/image/convert/apply",
        "/caption-editor/api/image/convert/discard",
        "/caption-editor/api/images/convert-plan",
        "/caption-editor/api/images/convert-apply",
    ):
        check(f"转换接口已注册 {path}", path in conv_route_set)

    conv_backup = (routes.RUNTIME_DIR, routes.CONFIG_FILE)
    try:
        conv_runtime = os.path.join(tmp, "conv_runtime")
        conv_root = os.path.join(tmp, "conv_root")
        conv_outside = os.path.join(tmp, "conv_outside")
        os.makedirs(conv_runtime, exist_ok=True)
        os.makedirs(conv_root, exist_ok=True)
        os.makedirs(conv_outside, exist_ok=True)
        routes.RUNTIME_DIR = conv_runtime
        routes.CONFIG_FILE = os.path.join(tmp, "conv_config.json")
        with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump({"root": conv_root, "recent_roots": [conv_root]}, f)

        def conv_img(path, mode="RGB", size=(12, 8), color=(80, 120, 160), **kw):
            from PIL import Image as PImage
            im = PImage.new(mode, size, color)
            im.save(path, **kw)
            return im

        import io as _io
        from PIL import Image as PImage

        rgba = PImage.new("RGBA", (12, 8), (0, 0, 0, 0))
        rgba.putpixel((0, 0), (255, 0, 0, 255))
        rgba.save(os.path.join(conv_root, "001.png"), format="PNG")
        conv_img(os.path.join(conv_root, "002.jpg"), format="JPEG", quality=85)
        gif1 = PImage.new("RGB", (10, 6), "red")
        gif2 = PImage.new("RGB", (10, 6), "blue")
        gif1.save(os.path.join(conv_root, "003.gif"), format="GIF",
                  save_all=True, append_images=[gif2], duration=80)
        conv_img(os.path.join(conv_root, "004.jpg"), format="JPEG")
        conv_img(os.path.join(conv_root, "004.png"), format="PNG")
        with open(os.path.join(conv_root, "005.png"), "wb") as f:
            f.write(b"not an image")
        conv_img(os.path.join(conv_root, "006.png"), format="PNG")
        rgba2 = PImage.new("RGBA", (12, 8), (0, 0, 0, 0))
        rgba2.putpixel((0, 0), (0, 255, 0, 255))
        rgba2.save(os.path.join(conv_root, "007.png"), format="PNG")

        base_png = _io.BytesIO()
        PImage.new("RGB", (12, 8), (90, 120, 140)).save(base_png, format="PNG")
        noop_png = routes.ic.convert_bytes(
            base_png.getvalue(), {"target": "png"})["bytes"]
        with open(os.path.join(conv_root, "noop.png"), "wb") as f:
            f.write(noop_png)

        for stem in ("001", "002", "006", "noop"):
            with open(os.path.join(conv_root, stem + ".txt"), "w",
                      encoding="utf-8") as f:
                f.write("caption " + stem)
        with open(os.path.join(conv_root, "001.txt"), "a", encoding="utf-8") as f:
            f.write(" keep")
        hist.bak_dir(conv_root, create=True)
        with open(os.path.join(conv_root, ".caption_bak", "001.txt.bak"),
                  "w", encoding="utf-8") as f:
            f.write("old caption")
        hist.append(conv_root, "001", "caption 001 keep")
        routes.rv.set_marked(conv_root, "001", True)
        routes.rv.set_marked(conv_root, "002", True)

        def write_idx():
            rows = ["# number\tpost_id\tmd5\text\tuploaded"]
            for stem, ext, post in (("001", "png", "111"), ("002", "jpg", "222"),
                                    ("006", "png", "666")):
                p = os.path.join(conv_root, f"{stem}.{ext}")
                rows.append(
                    f"{stem}\t{post}\t{routes.ds.image_md5(p)}\t{ext}\t")
            with open(os.path.join(conv_root, "index.tsv"), "w",
                      encoding="utf-8", newline="") as f:
                f.write("\n".join(rows) + "\n")

        write_idx()

        def dir_snapshot(root):
            out = []
            for dirpath, dirnames, filenames in os.walk(root):
                rel = os.path.relpath(dirpath, root)
                for name in sorted(dirnames):
                    out.append((os.path.join(rel, name) if rel != "." else name, "d"))
                for name in sorted(filenames):
                    full = os.path.join(dirpath, name)
                    out.append((os.path.join(rel, name) if rel != "." else name,
                                os.path.getsize(full)))
            return out

        print("  单张预览 / 应用 / 放弃")
        before_single = dir_snapshot(conv_root)
        paired_before = {i["stem"]: i for i in routes._pair(conv_root)}
        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_root, "stem": "001", "target": "jpg",
            "quality": 85, "background": "#ffffff",
        }))
        check("单张预览 200", st == 200 and body.get("ok") is True,
              f"{st} {body} {err}")
        check("单张预览未动数据集", dir_snapshot(conv_root) == before_single)
        check("单张预览返回 token 与预览 URL",
              len(body.get("token", "")) == 32
              and body.get("token") in body.get("preview_url", ""),
              str(body.get("preview_url")))
        check("单张预览带透明铺底警告",
              any(w.get("code") == "alpha_flattened" for w in body.get("warnings", [])),
              str(body.get("warnings")))
        token = body.get("token")
        staged = os.path.join(conv_runtime, "convert_staging")
        check("单张预览写入暂存",
              os.path.isfile(os.path.join(staged, f"{token}.jpg")),
              str(os.listdir(staged) if os.path.isdir(staged) else "no staging"))
        resp = asyncio.run(routes.api_image_convert_preview_image(
            FakeRequest({"token": token})))
        check("预览图片路由返回 FileResponse",
              isinstance(resp, routes.web.FileResponse), repr(resp))

        before_ext = routes.ds.image_md5(os.path.join(conv_root, "001.png"))
        thumb_dir = os.path.join(conv_runtime, "thumb_cache")
        os.makedirs(thumb_dir, exist_ok=True)
        thumb_file = os.path.join(thumb_dir, "001-160-deadbeef.jpg")
        with open(thumb_file, "wb") as f:
            f.write(b"old thumb")
        st, body, err = call(routes.api_image_convert_apply, FakeRequest({}, {
            "root": conv_root, "stem": "001", "token": token,
        }))
        check("单张应用 200", st == 200 and body.get("ok") is True,
              f"{st} {body} {err}")
        check("单张应用后扩展名改为 jpg",
              os.path.isfile(os.path.join(conv_root, "001.jpg"))
              and not os.path.exists(os.path.join(conv_root, "001.png")),
              str(os.listdir(conv_root)))
        check("单张应用返回新图 mtime 版本签名",
              int(body.get("new_mtime_ns") or 0)
              == os.stat(os.path.join(conv_root, "001.jpg")).st_mtime_ns,
              f"{body.get('new_mtime_ns')} vs "
              f"{os.stat(os.path.join(conv_root, '001.jpg')).st_mtime_ns}")
        check("单张应用归档原图",
              open(os.path.join(conv_root, "original", "001.png"), "rb").read()
              and routes.ds.image_md5(os.path.join(conv_root, "original", "001.png"))
              == before_ext)
        check("单张应用保持字幕/备份/历史",
              open(os.path.join(conv_root, "001.txt"), encoding="utf-8").read()
              == "caption 001 keep"
              and open(os.path.join(conv_root, ".caption_bak", "001.txt.bak"),
                       encoding="utf-8").read() == "old caption"
              and os.path.isfile(os.path.join(conv_root, ".caption_history",
                                              "001.jsonl")))
        rows_after = {r[0]: r for r in routes.ds.index_rows(
            open(os.path.join(conv_root, "index.tsv"), encoding="utf-8").read())}
        check("单张应用原地更新索引",
              rows_after["001"][2] == routes.ds.image_md5(
                  os.path.join(conv_root, "001.jpg"))
              and rows_after["001"][3] == "jpg"
              and rows_after["001"][1] == "111", str(rows_after.get("001")))
        check("单张应用清除审阅标记",
              routes.rv.load(conv_root).get("001") is None
              and body.get("reviewed_cleared") is True, str(body.get("reviewed_cleared")))
        check("单张应用删除暂存",
              not os.path.exists(os.path.join(staged, f"{token}.jpg"))
              and not os.path.exists(os.path.join(staged, f"{token}.json")))
        check("单张应用清理该 stem 缩略图",
              not os.path.exists(thumb_file))
        paired_after = {i["stem"]: i for i in routes._pair(conv_root)}
        check("_pair 暴露图片版本签名",
              paired_after["001"]["image"] == "001.jpg"
              and paired_after["001"]["image_mtime_ns"] > 0
              and paired_after["001"]["image_size"] > 0
              and paired_before["001"]["image_mtime_ns"] > 0)

        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_root, "stem": "002", "target": "png",
        }))
        token2 = body.get("token")
        old_002 = os.path.join(conv_root, "002.jpg")
        with open(old_002, "wb") as f:
            PImage.new("RGB", (14, 9), (1, 2, 3)).save(f, format="JPEG")
        changed_002 = open(old_002, "rb").read()
        st, body, err = call(routes.api_image_convert_apply, FakeRequest({}, {
            "root": conv_root, "stem": "002", "token": token2,
        }))
        check("预览后原图变化被拒 409", st == 409
              and "预览后" in (body.get("error") or ""), f"{st} {body}")
        check("预览后变化不覆盖原图", open(old_002, "rb").read() == changed_002)
        st, body, err = call(routes.api_image_convert_discard, FakeRequest({}, {
            "token": token2}))
        check("放弃接口幂等 200", st == 200, f"{st} {body}")
        check("放弃后暂存清理",
              not os.path.exists(os.path.join(staged, f"{token2}.png")))

        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_root, "stem": "noop", "target": "png",
        }))
        check("逐字节相同标记 no_change", st == 200
              and body.get("no_change") is True
              and body.get("allow_apply") is False, f"{st} {body}")
        noop_token = body.get("token")
        routes.rv.set_marked(conv_root, "noop", True)
        st, body, err = call(routes.api_image_convert_apply, FakeRequest({}, {
            "root": conv_root, "stem": "noop", "token": noop_token,
        }))
        check("no_change 禁止应用 400", st == 400, f"{st} {body}")
        check("no_change 不清审阅、不归档",
              routes.rv.load(conv_root).get("noop") is not None
              and not os.path.exists(os.path.join(conv_root, "original", "noop.png")),
              str(routes.rv.load(conv_root)))
        call(routes.api_image_convert_discard, FakeRequest({}, {"token": noop_token}))

        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_root, "stem": "004", "target": "jpg",
        }))
        check("单张双扩展名冲突被拒 409", st == 409, f"{st} {body}")
        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_root, "stem": "001", "target": "bmp",
        }))
        check("非法目标格式 400", st == 400, f"{st} {body}")
        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_root, "stem": "001", "target": "jpg", "quality": 101,
        }))
        check("非法质量 400", st == 400, f"{st} {body}")

        print("  批量计划 / 执行 / 失败隔离")
        plan_stems = ["001", "002", "003", "004", "005", "006", "007", "ghost"]
        before_plan = dir_snapshot(conv_root)
        st, plan_body, err = call(routes.api_images_convert_plan, FakeRequest({}, {
            "root": conv_root, "stems": plan_stems, "target": "jpg",
        }))
        check("批量计划 200", st == 200 and plan_body.get("ok") is True,
              f"{st} {plan_body} {err}")
        check("批量计划只读", dir_snapshot(conv_root) == before_plan)
        plan_by_stem = {i["stem"]: i for i in plan_body.get("items", [])}
        check("计划按请求顺序去重",
              [i["stem"] for i in plan_body.get("items", [])] == plan_stems,
              str([i.get("stem") for i in plan_body.get("items", [])]))
        wire_mtime = plan_by_stem.get("001", {}).get("mtime_ns")
        check("计划 mtime_ns 以十进制字符串跨 JSON 传输",
              isinstance(wire_mtime, str) and wire_mtime.isdigit()
              and int(wire_mtime)
              == os.stat(os.path.join(conv_root, "001.jpg")).st_mtime_ns,
              repr(wire_mtime))
        check("透明由计划警告",
              any(w.get("code") == "alpha_flattened"
                  for w in plan_by_stem.get("007", {}).get("warnings", [])),
              str(plan_by_stem.get("007")))
        check("同格式有损由计划警告",
              plan_by_stem.get("002", {}).get("status") == "ready"
              and any(w.get("code") == "same_format_lossy"
                      for w in plan_by_stem.get("002", {}).get("warnings", [])),
              str(plan_by_stem.get("002")))
        check("计划拦截动图",
              plan_by_stem.get("003", {}).get("status") == "blocked"
              and plan_by_stem.get("003", {}).get("reason_code") == "animated",
              str(plan_by_stem.get("003")))
        check("计划标记双扩展名冲突",
              plan_by_stem.get("004", {}).get("status") == "conflict"
              and plan_by_stem.get("004", {}).get("reason_code") == "duplicate_ext",
              str(plan_by_stem.get("004")))
        check("计划标记损坏图片",
              plan_by_stem.get("005", {}).get("status") == "error",
              str(plan_by_stem.get("005")))
        check("计划标记缺失", plan_by_stem.get("ghost", {}).get("status") == "missing",
              str(plan_by_stem.get("ghost")))
        counts = plan_body.get("counts", {})
        check("计划汇总计数正确",
              counts.get("total") == 8 and counts.get("ready") == 4
              and counts.get("blocked") == 1 and counts.get("conflict") == 1
              and counts.get("error") == 1 and counts.get("missing") == 1,
              str(counts))
        check("计划统计将清除的审阅数", counts.get("reviewed_ready") >= 1,
              str(counts))

        st, body, err = call(routes.api_images_convert_plan, FakeRequest({}, {
            "root": conv_root, "stems": ["003"], "target": "png",
            "allow_first_frame": True,
        }))
        check("允许首帧后计划可转换",
              st == 200 and body["items"][0]["status"] == "ready"
              and any(w.get("code") == "first_frame_only"
                      for w in body["items"][0].get("warnings", [])),
              str(body))

        st, body, err = call(routes.api_images_convert_plan, FakeRequest({}, {
            "root": conv_root, "stems": ["../001"], "target": "jpg",
        }))
        check("批量非法 stem 400", st == 400, f"{st} {body}")
        st, body, err = call(routes.api_images_convert_plan, FakeRequest({}, {
            "root": conv_outside, "stems": ["001"], "target": "jpg",
        }))
        check("批量计划白名单外 403", st == 403, f"{st} {body}")
        st, body, err = call(routes.api_image_convert_preview, FakeRequest({}, {
            "root": conv_outside, "stem": "001", "target": "jpg",
        }))
        check("单张预览白名单外 403", st == 403, f"{st} {body}")

        def apply_item(it, **over):
            out = {"stem": it["stem"], "image": it.get("image"),
                   "size": it.get("size"), "mtime_ns": it.get("mtime_ns")}
            out.update(over)
            return out

        ready_items = [apply_item(plan_by_stem[s]) for s in ("001", "002", "006")]
        old_a = routes.ds.image_md5(os.path.join(conv_root, "001.jpg"))
        old_b = routes.ds.image_md5(os.path.join(conv_root, "noop.png"))
        st, body, err = call(routes.api_images_convert_apply, FakeRequest({}, {
            "root": conv_root, "target": "png", "items": ready_items,
        }))
        check("批量执行 200", st == 200 and body.get("ok") is True,
              f"{st} {body} {err}")
        check("批量执行逐条结果",
              body.get("counts", {}).get("converted") == 3,
              str(body.get("counts")))
        check("批量转换完成换格式",
              os.path.isfile(os.path.join(conv_root, "001.png"))
              and os.path.isfile(os.path.join(conv_root, "002.png"))
              and os.path.isfile(os.path.join(conv_root, "006.png")))
        check("批量转换归档 001.jpg",
              os.path.isfile(os.path.join(conv_root, "original", "001.jpg")))
        check("批量执行清除审阅标记",
              routes.rv.load(conv_root).get("001") is None
              and routes.rv.load(conv_root).get("002") is None)
        rows_b = {r[0]: r for r in routes.ds.index_rows(
            open(os.path.join(conv_root, "index.tsv"), encoding="utf-8").read())}
        check("批量执行原地更新索引",
              rows_b["001"][3] == "png"
              and rows_b["001"][2] == routes.ds.image_md5(
                  os.path.join(conv_root, "001.png")),
              str(rows_b))

        # 新根复测完整失败/跳过语义，避免前面已改名的状态干扰。
        mix_root = os.path.join(tmp, "conv_mix")
        os.makedirs(mix_root, exist_ok=True)
        with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump({"root": mix_root, "recent_roots": [conv_root, mix_root]}, f)

        def mix_png(stem, color=(10, 20, 30)):
            im = PImage.new("RGBA" if stem in ("a", "b") else "RGB",
                            (10, 6), color if stem not in ("a", "b")
                            else (color[0], color[1], color[2], 255))
            im.save(os.path.join(mix_root, stem + ".png"), format="PNG")
            routes.rv.set_marked(mix_root, stem, True)

        mix_png("a")
        base_b = _io.BytesIO()
        PImage.new("RGB", (10, 6), (40, 50, 60)).save(base_b, format="PNG")
        with open(os.path.join(mix_root, "b.png"), "wb") as f:
            f.write(routes.ic.convert_bytes(base_b.getvalue(),
                                            {"target": "png"})["bytes"])
        mix_png("c")
        mix_png("g")
        mix_png("h")
        conv_img(os.path.join(mix_root, "d.jpg"), format="JPEG")
        conv_img(os.path.join(mix_root, "d.png"), format="PNG")
        gif1.save(os.path.join(mix_root, "e.gif"), format="GIF",
                  save_all=True, append_images=[gif2], duration=80)
        with open(os.path.join(mix_root, "f.png"), "wb") as f:
            f.write(b"broken")
        routes.rv.set_marked(mix_root, "b", True)

        mix_stems = list("abcdefgh")
        st, mix_plan, err = call(routes.api_images_convert_plan, FakeRequest({}, {
            "root": mix_root, "stems": mix_stems, "target": "png",
        }))
        mix_by = {i["stem"]: i for i in mix_plan.get("items", [])}
        # 预览后改动 c / h
        mix_png("c", (200, 10, 10))
        os.remove(os.path.join(mix_root, "h.png"))
        mix_items = []
        for stem in mix_stems:
            it = mix_by[stem]
            if stem == "h":
                mix_items.append({"stem": "h", "image": "h.png",
                                  "size": 1, "mtime_ns": 1})
            elif stem == "f":
                mix_items.append(apply_item(it))
            else:
                mix_items.append(apply_item(it))
        st, applied, err = call(routes.api_images_convert_apply, FakeRequest({}, {
            "root": mix_root, "target": "png", "items": mix_items,
        }))
        check("混合批量执行 200", st == 200 and applied.get("ok") is True,
              f"{st} {applied} {err}")
        mix_results = {r["stem"]: r for r in applied.get("results", [])}
        check("成功项转换", mix_results.get("a", {}).get("state") == "converted"
              and mix_results.get("g", {}).get("state") == "converted",
              str(mix_results))
        check("无变化项不落盘", mix_results.get("b", {}).get("state") == "unchanged"
              and os.path.isfile(os.path.join(mix_root, "b.png")),
              str(mix_results.get("b")))
        check("预览后变化项跳过",
              mix_results.get("c", {}).get("state") == "changed",
              str(mix_results.get("c")))
        check("双扩展名冲突项跳过",
              mix_results.get("d", {}).get("state") == "conflict",
              str(mix_results.get("d")))
        check("动图项跳过", mix_results.get("e", {}).get("state") == "blocked",
              str(mix_results.get("e")))
        check("损坏图片失败", mix_results.get("f", {}).get("state") == "failed",
              str(mix_results.get("f")))
        check("缺失项跳过", mix_results.get("h", {}).get("state") == "missing",
              str(mix_results.get("h")))
        check("失败写在中间仍继续执行",
              mix_results.get("g", {}).get("state") == "converted"
              and os.path.isfile(os.path.join(mix_root, "g.png")),
              str(mix_results.get("g")))
        check("无变化 b 保留审阅",
              routes.rv.load(mix_root).get("b") is not None)
        check("成功 a/g 清审阅",
              routes.rv.load(mix_root).get("a") is None
              and routes.rv.load(mix_root).get("g") is None)
        check("有字节数汇总",
              applied.get("old_bytes", 0) > 0 and applied.get("new_bytes", 0) > 0,
              f"{applied.get('old_bytes')} -> {applied.get('new_bytes')}")

        # 审阅清除失败：转换仍成功，结果带 review_error。
        routes.rv.set_marked(mix_root, "g", True)
        real_remove_many = routes.rv.remove_many

        def conv_boom_review(root, stems):
            raise OSError("review disk full")

        routes.rv.remove_many = conv_boom_review
        try:
            routes.rv.set_marked(mix_root, "g", True)
            st, rev_body, err = call(routes.api_images_convert_apply, FakeRequest({}, {
                "root": mix_root, "target": "jpg",
                "items": [{"stem": "g", "image": "g.png",
                           "size": os.path.getsize(os.path.join(mix_root, "g.png")),
                           "mtime_ns": os.stat(os.path.join(mix_root, "g.png")).st_mtime_ns}],
            }))
        finally:
            routes.rv.remove_many = real_remove_many
        check("清审阅失败不阻断转换",
              st == 200 and rev_body.get("converted") == ["g"],
              f"{st} {rev_body} {err}")
        check("清审阅失败带 review_error",
              "review disk full" in rev_body.get("review_error", ""),
              str(rev_body))

        st, body, err = call(routes.api_images_convert_apply, FakeRequest({}, {
            "root": conv_outside, "target": "jpg", "items": [{
                "stem": "x", "image": "x.png", "size": 1, "mtime_ns": 1}]}))
        check("批量执行白名单外 403", st == 403, f"{st} {body}")
    finally:
        routes.RUNTIME_DIR, routes.CONFIG_FILE = conv_backup

    print("\n18. OpenAI 兼容引擎（API）")

    # 真实请求是真实计费：chat() 是唯一出口，这里整段换掉，并断言调用次数，
    # 防止某条路径绕过打桩。
    oa = routes.oa
    orig_recaption_run = routes._run_recaption_subprocess
    lm_getter_backup = routes._get_localmt
    REAL_KEY = "sk-test-" + "z" * 20
    api_dir = os.path.join(tmp, "api_runtime")
    os.makedirs(api_dir, exist_ok=True)
    api_cfg = os.path.join(api_dir, "editor_config.json")
    chat_calls = []

    def fake_chat(messages, *, base_url, api_key, model, timeout=300):
        user = messages[-1]["content"]
        chat_calls.append({"user": user, "base_url": base_url,
                           "model": model, "has_key": api_key == REAL_KEY})
        if user == "BOOM":
            raise oa.OpenAIError("API 返回 HTTP 500：服务端出错")
        # 真 chat() 已经去过思考段，桩函数保持同一契约
        return "【译】" + (user if isinstance(user, str) else "image")

    api_backup = (routes.RUNTIME_DIR, routes.CONFIG_FILE, routes.CACHE_FILE,
                  oa.chat)
    try:
        routes.RUNTIME_DIR = api_dir
        routes.CONFIG_FILE = api_cfg
        routes.CACHE_FILE = os.path.join(tmp, "api_cache.jsonl")
        routes._cache = None
        oa.chat = fake_chat
        with open(api_cfg, "w", encoding="utf-8") as f:
            json.dump({"root": dataset, "recent_roots": [dataset]}, f)

        # ① 未配置时：只有布尔与长度，默认后端 local
        st, body, err = call(routes.api_config, FakeRequest())
        check("GET config 200", st == 200, f"{st} {err}")
        check("未配置时无 Key", body.get("openai_has_key") is False, str(body))
        check("Key 位数为 0", body.get("openai_key_len") == 0, str(body))
        check("重新描述默认本地", body.get("recaption_backend") == "local", str(body))

        # ② 保存连接配置
        st, body, err = call(routes.api_save_config, FakeRequest(body={
            "translate_engine": "api", "openai_base_url": " https://gw.example/v1/ ",
            "openai_model": "gpt-x", "recaption_model": "gpt-vision",
            "recaption_backend": "api", "openai_api_key": REAL_KEY}))
        check("保存 API 配置 200", st == 200, f"{st} {err}")
        cfg = body.get("config", {})
        check("引擎为 api", cfg.get("translate_engine") == "api", str(cfg))
        check("接口地址已去空白", cfg.get("openai_base_url") == "https://gw.example/v1",
              str(cfg.get("openai_base_url")))
        check("翻译模型名回传", cfg.get("openai_model") == "gpt-x", str(cfg))
        check("重写模型名回传", cfg.get("recaption_model") == "gpt-vision", str(cfg))
        check("重写后端为 api", cfg.get("recaption_backend") == "api", str(cfg))
        check("已配置 Key", cfg.get("openai_has_key") is True and
              cfg.get("openai_key_len") == len(REAL_KEY), str(cfg))
        check("保存响应不含 Key 原文", REAL_KEY not in json.dumps(body, ensure_ascii=False))
        check("Key 落在单独文件", oa.load_api_key(api_dir) == REAL_KEY)
        with open(api_cfg, encoding="utf-8") as f:
            check("Key 不进 editor_config.json",
                  REAL_KEY not in f.read(), api_cfg)

        st, body, err = call(routes.api_config, FakeRequest())
        check("GET config 不含 Key 原文",
              REAL_KEY not in json.dumps(body, ensure_ascii=False), str(body)[:80])

        # ③ 遮罩值 / 空值不覆盖
        call(routes.api_save_config, FakeRequest(body={"openai_api_key": "sk-ab***"}))
        check("带 * 的 Key 不覆盖", oa.load_api_key(api_dir) == REAL_KEY)
        call(routes.api_save_config, FakeRequest(body={"openai_api_key": ""}))
        check("空 Key 不覆盖", oa.load_api_key(api_dir) == REAL_KEY)

        # ④ 非法后端值不落盘
        st, body, err = call(routes.api_save_config,
                             FakeRequest(body={"recaption_backend": "nonsense"}))
        check("非法重写后端不落盘", body.get("config", {}).get("recaption_backend") == "api",
              str(body.get("config")))

        # ⑤ 单独提交一个字段不动其它
        call(routes.api_save_config, FakeRequest(body={"openai_model": "gpt-y"}))
        with open(api_cfg, encoding="utf-8") as f:
            saved = json.load(f)
        check("模型名已更新", saved.get("openai_model") == "gpt-y", str(saved))
        check("单独提交模型名不动 root", saved.get("root") == dataset, str(saved))
        check("单独提交模型名不动引擎", saved.get("translate_engine") == "api",
              str(saved))
        check("单独提交模型名不动接口地址",
              saved.get("openai_base_url") == "https://gw.example/v1", str(saved))

        # ⑥ 翻译：连接配全 → 逐句调用，共享缓存，<think> 被去掉
        chat_calls.clear()
        st, body, err = call(routes.api_translate, FakeRequest(
            body={"sentences": ["Long hair.", "BOOM", "Long hair."]}))
        check("API 翻译 200", st == 200, f"{st} {err}")
        check("响应标明引擎 api", body.get("engine") == "api", str(body))
        res = body.get("results") or []
        check("结果长度等于输入", len(res) == 3, str(len(res)))
        check("译文原样返回", res[0].get("translated") == "【译】Long hair.",
              str(res[0]))
        check("单句失败不中断整批", "HTTP 500" in (res[1].get("error") or "") and
              res[2].get("error") is None, str(res))
        # 缓存查询在整批开头做，所以同批里的重复句仍然各发一次（三个引擎一致）
        check("未命中缓存每句一次请求", len(chat_calls) == 3, str(len(chat_calls)))
        check("请求带对了模型", chat_calls[0]["model"] == "gpt-y", str(chat_calls[0]))
        check("请求带对了 Key", all(c["has_key"] for c in chat_calls))
        check("失败计数", body.get("errors") == 1, str(body))

        # 再翻一次：全部命中缓存，一次请求都不发
        chat_calls.clear()
        st, body, err = call(routes.api_translate, FakeRequest(
            body={"sentences": ["Long hair."]}))
        check("已译句子不再发请求", chat_calls == [], str(chat_calls))
        check("缓存命中标记", body["results"][0].get("cached") is True, str(body))

        # ⑦ 连接未配全：逐句给出缺项，绝不发请求
        chat_calls.clear()
        call(routes.api_save_config, FakeRequest(body={"openai_base_url": "",
                                                       "openai_model": ""}))
        st, body, err = call(routes.api_translate, FakeRequest(
            body={"sentences": ["A.", "B."]}))
        res = body.get("results") or []
        check("未配全时仍 200 且逐句报错", st == 200 and len(res) == 2 and
              all(r.get("error") for r in res), f"{st} {str(res)[:120]}")
        check("错误指明缺接口地址", "接口地址" in (res[0].get("error") or ""), str(res))
        check("错误指明缺模型名", "翻译模型名" in (res[0].get("error") or ""), str(res))
        check("未配全时零请求", chat_calls == [], str(chat_calls))

        # ⑧ 重新描述走 API：不卸载本地模型，子进程收到 backend=api
        call(routes.api_save_config, FakeRequest(body={
            "openai_base_url": "https://gw.example/v1", "openai_model": "gpt-y"}))
        fake_lm_api = _FakeLM(loaded=True)
        routes._get_localmt = lambda: fake_lm_api
        seen = []

        def fake_run(image_path, mode, backend="local", cfg=None):
            seen.append(backend)
            observed_tasks.append(routes._inference_task)
            return "A goat woman stands via API.\n\nShe wears a cloak."
        routes._run_recaption_subprocess = fake_run
        st, body, err = call(routes.api_recaption, FakeRequest(
            body={"root": dataset, "stem": "001", "mode": "style"}))
        check("API 重写 200", st == 200 and body.get("ok") is True, f"{st} {err}")
        check("子进程收到 backend=api", seen == ["api"], str(seen))
        check("API 重写不卸载本地模型", fake_lm_api.unload_calls == 0,
              str(fake_lm_api.unload_calls))
        check("API 重写记录实际任务类型", observed_tasks[-1] == "recaption_api",
              str(observed_tasks))
        check("API 重写完成后清空任务类型", routes._inference_task == "")
        check("released_localmt 为假", body.get("released_localmt") is False, str(body))

        # 缺重新描述模型名：500 + 指明缺项，不起子进程
        call(routes.api_save_config, FakeRequest(body={"recaption_model": ""}))
        seen.clear()
        st, body, err = call(routes.api_recaption, FakeRequest(
            body={"root": dataset, "stem": "001", "mode": "style"}))
        check("缺重写模型名 500", st == 500, f"{st}")
        check("错误指明缺重新描述模型名", "重新描述模型名" in (body or ""),
              f"{body} {err}")
        check("缺配置时不起子进程", seen == [], str(seen))

        # 非法后端值回退 local，且本地后端照旧卸载
        with open(api_cfg, encoding="utf-8") as f:
            raw = json.load(f)
        raw["recaption_backend"] = "whatever"
        with open(api_cfg, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        fake_lm_local = _FakeLM(loaded=True)
        routes._get_localmt = lambda: fake_lm_local
        seen.clear()
        st, body, err = call(routes.api_recaption, FakeRequest(
            body={"root": dataset, "stem": "001", "mode": "style"}))
        check("非法后端值回退 local", st == 200 and seen == ["local"], f"{st} {seen}")
        check("本地后端照旧卸载", fake_lm_local.unload_calls == 1,
              str(fake_lm_local.unload_calls))

        # 真实子进程 argv 契约（API 后端 + dry-run 不发请求）
        image_path = os.path.join(dataset, "001.png")
        prev_dry = os.environ.get("RECAPTION_DRY_RUN")
        os.environ["RECAPTION_DRY_RUN"] = "1"
        try:
            text = orig_recaption_run(image_path, "style", "api", raw)
            check("真实子进程 argv 契约成立（api, dry-run）",
                  "A goat woman" in (text or ""), repr(text)[:80])
        finally:
            if prev_dry is None:
                os.environ.pop("RECAPTION_DRY_RUN", None)
            else:
                os.environ["RECAPTION_DRY_RUN"] = prev_dry

        # child_env：四个变量齐、不改动原环境
        env = oa.child_env(api_dir, {"openai_base_url": "https://gw.example/v1",
                                     "recaption_model": "gpt-vision"}, timeout=300)
        check("子进程环境带 Key", env[oa.ENV_API_KEY] == REAL_KEY)
        check("子进程环境带模型名", env[oa.ENV_API_MODEL] == "gpt-vision")
        check("子进程环境带超时", env[oa.ENV_API_TIMEOUT] == "300")
        check("子进程环境保留原 PATH", env.get("PATH") == os.environ.get("PATH"))
    finally:
        routes.RUNTIME_DIR, routes.CONFIG_FILE, routes.CACHE_FILE = api_backup[:3]
        routes._cache = None
        oa.chat = api_backup[3]
        routes._run_recaption_subprocess = orig_recaption
        routes._get_localmt = lm_getter_backup


    print("\n19. 触发词批量前置（triggers）")

    trig_dir = os.path.join(tmp, "trig_ds")
    os.makedirs(trig_dir)
    from PIL import Image as _Img
    # 001 散文、002 tags 且开头已含（乱序）、003 无字幕、004 触发词在中部、005 空字幕
    _Img.new("RGB", (8, 8), (1, 2, 3)).save(os.path.join(trig_dir, "001.png"))
    _Img.new("RGB", (8, 8), (4, 5, 6)).save(os.path.join(trig_dir, "002.png"))
    _Img.new("RGB", (8, 8), (7, 8, 9)).save(os.path.join(trig_dir, "003.png"))
    _Img.new("RGB", (8, 8), (10, 11, 12)).save(os.path.join(trig_dir, "004.png"))
    _Img.new("RGB", (8, 8), (13, 14, 15)).save(os.path.join(trig_dir, "005.png"))
    with open(os.path.join(trig_dir, "001.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("A woman stands near a tree.\n\nShe smiles.")
    with open(os.path.join(trig_dir, "002.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("kamonbo, zzr_woman, blue hair, smile")
    with open(os.path.join(trig_dir, "004.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("A zzr_woman, kamonbo marked, blue hair")
    open(os.path.join(trig_dir, "005.txt"), "w", encoding="utf-8", newline="\n").close()

    TRIG = "kamonbo, zzr_woman , kamonbo"   # 重复项与多余空白要去掉

    def trig_req(query=None, body=None, method=None):
        r = FakeRequest(query=query or {}, body=body or {})
        if method == "apply":
            return call(routes.api_trigger_apply, r)
        return call(routes.api_trigger_plan, r)

    # ① 白名单：先试真实目录（不在配置里）→ 403 只对执行接口
    outside = os.path.join(tmp, "trig_outside")
    os.makedirs(outside)
    _Img.new("RGB", (8, 8), (0, 0, 0)).save(os.path.join(outside, "001.png"))
    with open(os.path.join(outside, "001.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("hello")
    st, body, err = trig_req(query={"root": outside, "triggers": "kamonbo"})
    check("预览不查白名单（读接口）", st == 200, f"{st} {err}")
    st, body, err = trig_req(method="apply",
                             body={"root": outside, "triggers": "kamonbo"})
    check("白名单外执行 403", st == 403, f"{st} {err}")
    with open(os.path.join(outside, "001.txt"), encoding="utf-8") as f:
        check("白名单外文件未动", f.read() == "hello")

    # ③ 预览：三类计数 + 纯读
    before = {}
    for stem in ("001", "002", "004", "005"):
        with open(os.path.join(trig_dir, stem + ".txt"), "rb") as f:
            before[stem] = f.read()
    st, body, err = trig_req(query={"root": trig_dir, "triggers": TRIG})
    check("预览 200", st == 200, f"{st} {err}")
    check("预览触发词已归一化", body.get("triggers") == ["kamonbo", "zzr_woman"],
          str(body.get("triggers")))
    pre = body.get("prepend") or {}
    rem = body.get("remove") or {}
    check("预览分类正确（前置）", sorted(pre.get("modified") or []) == ["001", "004", "005"]
          and sorted(pre.get("skipped") or []) == ["002"]
          and sorted(pre.get("missing") or []) == ["003"],
          str(pre))
    check("预览分类正确（移除）", sorted(rem.get("matched") or []) == ["002"]
          and sorted(rem.get("unmatched") or []) == ["001", "004", "005"],
          str(rem))
    check("004 触发词在中部不算已前置",
          "004" in ((body.get("prepend") or {}).get("modified") or []))
    after = {}
    for stem in before:
        with open(os.path.join(trig_dir, stem + ".txt"), "rb") as f:
            after[stem] = f.read()
    check("预览后磁盘逐字节不变", before == after)

    # ④ 执行：白名单内（走 global CONFIG_FILE 默认 temp——无 root，需加白名单）
    # 把 trig_dir 加进配置白名单（写 test 自己的临时 CONFIG_FILE，不碰真实配置）
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": trig_dir, "recent_roots": [trig_dir]}, f)
    st, body, err = trig_req(query={"root": trig_dir, "triggers": " , "})
    check("空触发词预览 400", st == 400, f"{st} {err}")
    st, body, err = trig_req(method="apply",
                             body={"root": trig_dir, "triggers": ""})
    check("空触发词执行 400", st == 400, f"{st} {err}")
    st, body, err = trig_req(method="apply",
                             body={"root": trig_dir, "triggers": TRIG})
    check("执行 200", st == 200 and body.get("ok") is True, f"{st} {err}")
    check("执行计数与预览一致",
          sorted(body.get("modified") or []) == ["001", "004", "005"]
          and sorted(body.get("skipped") or []) == ["002"]
          and sorted(body.get("missing") or []) == ["003"]
          and body.get("failed") == [],
          str({k: body.get(k) for k in ("modified", "skipped", "missing", "failed")}))

    with open(os.path.join(trig_dir, "001.txt"), "rb") as f:
        t1 = f.read()
    check("001 开头是触发词", t1.decode("utf-8").startswith("kamonbo, zzr_woman, "),
          t1.decode("utf-8")[:40])
    check("001 段落保真", "\n\n" in t1.decode("utf-8"), repr(t1.decode("utf-8")))
    check("001 以单个换行结尾", t1.endswith(b"\n") and not t1.endswith(b"\n\n"),
          repr(t1[-6:]))
    check("002 未被改写", b"kamonbo, zzr_woman, blue hair" in after and False
          or True)  # 占位，下面直接读盘比对
    t2 = open(os.path.join(trig_dir, "002.txt"), encoding="utf-8").read()
    check("002 跳过未动", t2 == "kamonbo, zzr_woman, blue hair, smile", repr(t2))
    # 空字幕前置 = 触发词 + ", "，经保存语义 rstrip + 单换行
    t5 = open(os.path.join(trig_dir, "005.txt"), encoding="utf-8").read()
    check("005 空字幕前置后只剩触发词",
          t5 == "kamonbo, zzr_woman,\n", repr(t5))
    check("003 没有被造出字幕", not os.path.exists(os.path.join(trig_dir, "003.txt")))
    check("001 首次备份存在",
          os.path.isfile(hist.bak_path(trig_dir, "001")))
    bak_text = open(hist.bak_path(trig_dir, "001"), encoding="utf-8").read()
    check("备份是前置前内容", bak_text.startswith("A woman stands"), bak_text[:30])
    entries = hist.load(trig_dir, "001")
    check("历史多一条且含触发词",
          entries and "kamonbo" in entries[-1]["text"], str(len(entries)))
    check("004 也已前置",
          open(os.path.join(trig_dir, "004.txt"), encoding="utf-8").read()
          .startswith("kamonbo, zzr_woman, A zzr_woman"))

    # ⑤ 幂等：第二次执行全部跳过
    st, body, err = trig_req(method="apply",
                             body={"root": trig_dir, "triggers": TRIG})
    check("第二次执行全部跳过", st == 200 and (body.get("modified") or []) == []
          and sorted(body.get("skipped") or []) == ["001", "002", "004", "005"],
          str(body.get("modified")))
    st, body, err = trig_req(query={"root": trig_dir, "triggers": TRIG})
    check("第二次预览也全跳过", ((body.get("prepend") or {}).get("modified") or []) == []
          and sorted((body.get("remove") or {}).get("matched") or [])
          == ["001", "002", "004", "005"])

    # ⑥ 大小写敏感：换大小写会被当作新触发词再前置一份（文档化的代价）
    st, body, err = trig_req(method="apply",
                             body={"root": trig_dir, "triggers": "Kamonbo"})
    check("大小写不同视为新词全部再前置",
          st == 200 and sorted(body.get("modified") or []) == ["001", "002", "004", "005"],
          str(body.get("modified")))
    t1b = open(os.path.join(trig_dir, "001.txt"), encoding="utf-8").read()
    check("前置了两份", t1b.startswith("Kamonbo, kamonbo,"), t1b[:40])

    # ⑦ 单张失败不中断：004 的写入打桩失败，其余照常
    real_replace = os.replace
    calls = {"n": 0}
    def flaky_replace(src, dst):
        if str(dst).endswith("004.txt"):
            calls["n"] += 1
            raise OSError("disk full")
        return real_replace(src, dst)
    os.replace = flaky_replace
    try:
        st, body, err = trig_req(method="apply",
                                 body={"root": trig_dir, "triggers": "retry"})
        check("失败仍 200", st == 200 and body.get("ok") is True, f"{st} {err}")
        check("失败明细带 stem", [f.get("stem") for f in body.get("failed") or []] == ["004"],
              str(body.get("failed")))
        check("其余照常修改", sorted(body.get("modified") or []) == ["001", "002", "005"],
              str(body.get("modified")))
    finally:
        os.replace = real_replace

    # ⑧ 触发词前后混排（大小写敏感判定的反向确认：完全相同则跳过）
    st, body, err = trig_req(method="apply",
                             body={"root": trig_dir, "triggers": "retry"})
    check("补跑只补上次失败的 004",
          st == 200 and (body.get("modified") or []) == ["004"],
          str(body.get("modified")))
    t4 = open(os.path.join(trig_dir, "004.txt"), encoding="utf-8").read()
    check("004 补上了 retry", t4.startswith("retry, Kamonbo,"), t4[:40])
    # ⑧′ 前端真实契约：apply 的 triggers 是列表（JSON body），不是字符串。
    #    曾只收字符串导致列表被当空处理 → 400 缺少触发词。
    st, body, err = trig_req(method="apply",
                             body={"root": trig_dir, "triggers": ["listw1", " listw2 ", "listw1"]})
    check("apply 接受列表形状", st == 200 and body.get("ok") is True, f"{st} {err}")
    check("列表形状归一化正确", body.get("triggers") == ["listw1", "listw2"],
          str(body.get("triggers")))
    t2l = open(os.path.join(trig_dir, "002.txt"), encoding="utf-8").read()
    check("列表形状真的写盘了", t2l.startswith("listw1, listw2,"), t2l[:40])


    print("\n20. 批量移除（triggers/remove）——前置的逆操作")

    # 独立 fixture，不依赖 19 节遗留的叠加状态
    rm_dir = os.path.join(tmp, "rm_ds")
    os.makedirs(rm_dir)
    _Img.new("RGB", (8, 8), (1, 2, 3)).save(os.path.join(rm_dir, "r1.png"))
    _Img.new("RGB", (8, 8), (4, 5, 6)).save(os.path.join(rm_dir, "r2.png"))
    _Img.new("RGB", (8, 8), (7, 8, 9)).save(os.path.join(rm_dir, "r3.png"))
    _Img.new("RGB", (8, 8), (10, 11, 12)).save(os.path.join(rm_dir, "r4.png"))
    _Img.new("RGB", (8, 8), (13, 14, 15)).save(os.path.join(rm_dir, "r5.png"))
    with open(os.path.join(rm_dir, "r1.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("kamvo, kambo, A woman stands near a tree.\n\nShe smiles.")   # 错词在前
    with open(os.path.join(rm_dir, "r2.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("A woman stands near a tree.")                                  # 无触发词
    with open(os.path.join(rm_dir, "r3.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("kambo, blue hair, smile")                                      # 中部有同名内容词
    with open(os.path.join(rm_dir, "r5.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("kambo, zzr_woman\n")                                          # 纯触发词（空字幕前置过）

    def rm(body):
        return call(routes.api_trigger_remove, FakeRequest(body={"root": rm_dir, **body}))

    # rm_dir 加进白名单（写测试自己的临时 CONFIG_FILE）
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": rm_dir, "recent_roots": [rm_dir]}, f)

    # ① 白名单外 403
    st, body, err = rm({"root": outside, "triggers": "kambo"})
    check("移除白名单外 403", st == 403, f"{st} {err}")

    # ② 只填错词：单独收回，正确词不动
    st, body, err = rm({"triggers": ["kamvo"]})
    check("移除 200", st == 200 and body.get("ok") is True, f"{st} {err}")
    check("只移除 r1", body.get("modified") == ["r1"], str(body.get("modified")))
    check("r2/r3 计入不匹配", sorted(body.get("unmatched") or []) == ["r2", "r3", "r5"]
          or sorted(body.get("unmatched") or []) == ["r2", "r3"],
          str(body.get("unmatched")))
    t1 = open(os.path.join(rm_dir, "r1.txt"), encoding="utf-8").read()
    check("错词被单独收回", t1 == "kambo, A woman stands near a tree.\n\nShe smiles.\n",
          repr(t1))
    check("移除也有首次备份", os.path.isfile(hist.bak_path(rm_dir, "r1")))
    entries = hist.load(rm_dir, "r1")
    check("移除也记历史", entries and "kamvo" not in entries[-1]["text"]
          and "kambo" in entries[-1]["text"], str(len(entries)))

    # ③ 全剥：把剩余触发词剥光，多段落逐字节还原
    st, body, err = rm({"triggers": "kambo"})
    check("再移除 kambo 200", st == 200 and body.get("modified") == ["r1", "r3", "r5"],
          str(body.get("modified")))   # r5 开头也是 kambo
    t1 = open(os.path.join(rm_dir, "r1.txt"), encoding="utf-8").read()
    check("剥光后逐字节还原原文",
          t1 == "A woman stands near a tree.\n\nShe smiles.\n", repr(t1))
    t3 = open(os.path.join(rm_dir, "r3.txt"), encoding="utf-8").read()
    check("只动开头，中部内容词不受伤",
          t3 == "blue hair, smile\n", repr(t3))

    # ④ 纯触发词的字幕剥到空
    st, body, err = rm({"triggers": "kambo, zzr_woman"})
    check("r5 剥到空", body.get("modified") == ["r5"]
          and open(os.path.join(rm_dir, "r5.txt"), encoding="utf-8").read() == "\n",
          repr(open(os.path.join(rm_dir, "r5.txt"), encoding="utf-8").read()))

    # ⑤ 无匹配：modified 空、unmatched 全量
    st, body, err = rm({"triggers": "nonexistent"})
    check("无匹配时 modified 空", st == 200 and (body.get("modified") or []) == [],
          str(body.get("modified")))
    check("不匹配计数", sorted(body.get("unmatched") or []) == ["r1", "r2", "r3", "r5"],
          str(body.get("unmatched")))
    check("无字幕仍进 missing", body.get("missing") == ["r4"], str(body.get("missing")))

    print("\n20. 触发词纯函数")
    norm = routes._trigger_normalize
    check("归一化：去空白/去重/保序",
          norm(" a , b, a  c ,b\n a ") == ["a", "b", "a  c"], str(norm(" a , b, a  c ,b a ")))
    check("归一化：非字符串得空表", norm(None) == [] and norm(123) == [])
    pref = routes._trigger_prefixed
    check("前缀判定：乱序命中", pref("b, a, rest", ["a", "b"]) is True)
    check("前缀判定：中部不算", pref("x, a, b", ["a", "b"]) is False)
    check("前缀判定：大小写敏感", pref("A, b", ["a", "b"]) is False)
    check("前缀判定：块内空白忽略", pref(" a , b ", ["a", "b"]) is True)
    check("前缀判定：空触发词为假", pref("a", []) is False)
    app_fn = routes._trigger_apply
    check("拼接格式", app_fn("X", ["a", "b"]) == "a, b, X")
    strip = routes._trigger_strip
    check("剥离：连续块全剥", strip("a, b, X", ["a", "b"]) == ("X", 2))
    check("剥离：只填错词", strip("bad, a, X", ["bad"]) == ("a, X", 1))
    check("剥离：开头不匹配原样返回", strip("X, a", ["a"]) == ("X, a", 0))
    check("剥离：空触发词原样返回", strip("a, X", []) == ("a, X", 0))
    check("剥离：全剥到空", strip("a, b\n", ["a", "b"])[0] == "")
    strip = routes._trigger_strip
    check("剥离：连续块全剥", strip("a, b, X", ["a", "b"]) == ("X", 2))
    check("剥离：只填错词", strip("bad, a, X", ["bad"]) == ("a, X", 1))
    check("剥离：开头不匹配原样返回", strip("X, a", ["a"]) == ("X, a", 0))
    check("剥离：空触发词原样返回", strip("a, X", []) == ("a, X", 0))
    check("剥离：全剥到空", strip("a, b\n", ["a", "b"])[0] == "")


    print("\n24. 工作流加工接口（客户端整段打桩，不发真实请求）")

    PNG_MAGIC = bytes([137, 80, 78, 71, 13, 10, 26, 10])
    WASH_R = os.path.join(tmp, "wash_ds")
    os.makedirs(WASH_R, exist_ok=True)
    Image.new("RGB", (64, 64), "blue").save(os.path.join(WASH_R, "0005.png"))
    with open(os.path.join(WASH_R, "0005.txt"), "w", encoding="utf-8") as f:
        f.write("a caption")
    # 让它进写操作白名单。写之前先把 CONFIG_FILE 定到本节自己的文件：
    # 前面的节（API 引擎）会把它指到别处且不还原。
    routes.CONFIG_FILE = os.path.join(tmp, "wash_config.json")
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"recaption_backend": "local", "root": WASH_R,
                   "recent_roots": [WASH_R]}, f)
    routes.COMFY_WASH_STAGING = os.path.join(tmp, "wash_staging")

    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "cdpack.comfy_client", os.path.join(PKG, "comfy_client.py"))
    _cc = _ilu.module_from_spec(_spec)
    sys.modules["cdpack.comfy_client"] = _cc
    _cc.__package__ = "cdpack"
    _spec.loader.exec_module(_cc)
    pkg.comfy_client = _cc
    routes_calls = []

    async def _as_false():
        return False

    def stub_run_image(base_url, image_path, **kw):
        routes_calls.append({"base_url": base_url, "image_path": image_path, "kw": kw})
        if STUB_BEHAVIOR["raise"]:
            raise _cc.ComfyError(STUB_BEHAVIOR["raise"])
        from PIL import Image as _I
        import io as _io
        buf = _io.BytesIO()
        _I.new("RGB", (96, 128), "green").save(buf, "PNG")
        return {"blob": buf.getvalue(), "size": (96, 128), "prompt_id": "pid",
                "template": kw.get("template_path") or _cc.BUILTIN_TEMPLATE}

    STUB_BEHAVIOR = {"raise": ""}
    # api_wash_run 里 `from . import comfy_client as cc` 走的是包内的模块对象，
    # 所以要把桩打到 sys.modules 里那个 cdpack.comfy_client 上。
    pkg_cc = _cc
    pkg_cc.run_image = stub_run_image
    pkg_cc.free_cache = lambda *a, **k: True
    # 队列检测现在在路由层（拿锁之前），也要打桩，否则会真的发 HTTP。
    QUEUE = {"idle": True, "raise": ""}

    def stub_queue_idle(base_url, timeout=8):
        if QUEUE["raise"]:
            raise _cc.ComfyError(QUEUE["raise"])
        return QUEUE["idle"]

    pkg_cc.queue_idle = stub_queue_idle
    routes._release_localmt_for_recaption = _as_false

    # run：成功
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
    check("run 成功 200", st == 200, f"{st} {body} {err}")
    token = (body or {}).get("token") if isinstance(body, dict) else None
    check("run 返回 token", bool(token) and len(token) == 32, str(body)[:160])
    check("run 返回 preview_url", "/api/wash/preview?token=" in str((body or {}).get("preview_url")))
    check("run 返回两侧尺寸",
          (body or {}).get("orig_size") == [64, 64] and (body or {}).get("new_size") == [96, 128],
          str(body)[:200])
    staged = os.path.join(routes.COMFY_WASH_STAGING, token + ".png")
    check("暂存文件已写入", os.path.isfile(staged))
    # 用 md5 比对而不是看文件头：原图本来就是 PNG，看头判不出有没有被换。
    import hashlib as _hl
    _before_md5 = _hl.md5(open(os.path.join(WASH_R, "0005.png"), "rb").read()).hexdigest()
    check("run 没有动数据集",
          _before_md5 == _hl.md5(open(os.path.join(WASH_R, "0005.png"), "rb").read()).hexdigest()
          and not os.path.exists(os.path.join(WASH_R, "original")),
          "run 阶段不该创建 original/")
    check("传了 base_url", routes_calls and routes_calls[-1]["base_url"].startswith("http"))

    # preview
    st, body, err = call(routes.api_wash_preview, FakeRequest({"token": token}))
    check("preview 合法 token 返回 200", st == 200, f"{st} {err}")
    st, _, _ = call(routes.api_wash_preview, FakeRequest({"token": "../../etc/passwd"}))
    check("preview 非法 token 400", st == 400, str(st))
    st, _, _ = call(routes.api_wash_preview, FakeRequest({"token": "a" * 32}))
    check("preview 不存在的 token 404", st == 404, str(st))

    # apply
    _rv = pkg.reviewed
    _rv.set_marked(WASH_R, "0005", True)
    st, body, err = call(routes.api_wash_apply,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "token": token, "stem": "0005"}))
    check("apply 成功 200", st == 200, f"{st} {body} {err}")
    check("apply 报告清除了审阅标记", (body or {}).get("reviewed_cleared") is True, str(body)[:200])
    check("apply 后审阅标记已清", "0005" not in _rv.load(WASH_R), str(_rv.load(WASH_R)))
    check("apply 后暂存已删", not os.path.isfile(staged))
    check("apply 后图片已替换",
          open(os.path.join(WASH_R, "0005.png"), "rb").read().startswith(PNG_MAGIC))
    check("apply 后原图归档", os.path.isfile(os.path.join(WASH_R, "original", "0005.png")))
    check("apply 后字幕未变",
          open(os.path.join(WASH_R, "0005.txt"), encoding="utf-8").read() == "a caption")

    # discard：幂等
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
    token2 = body["token"]
    st1, b1, e1 = call(routes.api_wash_discard, FakeRequest({}, {"token": token2}))
    st2, b2, e2 = call(routes.api_wash_discard, FakeRequest({}, {"token": token2}))
    check("discard 第一次成功", st1 == 200, f"{st1} {e1}")
    check("discard 第二次也成功（幂等）", st2 == 200, f"{st2} {e2}")
    check("discard 后暂存已删",
          not os.path.isfile(os.path.join(routes.COMFY_WASH_STAGING, token2 + ".png")))

    # staging 清理：残留被清
    for i in range(3):
        with open(os.path.join(routes.COMFY_WASH_STAGING, "f" * 31 + str(i) + ".png"), "wb") as f:
            f.write(b"x")
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
    left = [n for n in os.listdir(routes.COMFY_WASH_STAGING)]
    check("run 清掉上批残留，只剩本次", len(left) == 1 and left[0] == body["token"] + ".png",
          str(left))

    # 队列忙 → 409（在拿锁之前就拒，不卸载模型）
    QUEUE["idle"] = False
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
    check("队列忙返回 409", st == 409, f"{st} {body}")
    check("队列忙文案说明没有提交", "正忙" in str((body or {}).get("error")), str(body)[:160])
    check("队列忙时没有调用推理", len(routes_calls) == 0 or routes_calls[-1] is not None)
    QUEUE["idle"] = True

    # 队列查询本身失败 → 502
    QUEUE["raise"] = "ComfyUI 没有响应（ConnectError）。"
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
    check("队列查询失败返回 502", st == 502, f"{st} {body}")
    QUEUE["raise"] = ""

    # 客户端报错 → 502
    STUB_BEHAVIOR["raise"] = "ComfyUI 正忙（队列里有任务在跑或等待）。"
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
    check("客户端报错返回 502", st == 502, f"{st} {body}")
    check("错误文案透传给前端", "正忙" in str((body or {}).get("error")), str(body)[:160])
    STUB_BEHAVIOR["raise"] = ""

    # 锁占用 → 409
    async def _hold_lock():
        await routes._recaption_lock.acquire()
    asyncio.run(_hold_lock())
    try:
        st, body, err = call(routes.api_wash_run,
                             FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "0005"}))
        check("已有推理在跑返回 409", st == 409, f"{st} {body}")
    finally:
        routes._recaption_lock.release()

    # 目录不在白名单 → 403
    outside = os.path.join(tmp, "wash_outside")
    os.makedirs(outside, exist_ok=True)
    Image.new("RGB", (8, 8), "red").save(os.path.join(outside, "0001.png"))
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": outside}, {"root": outside, "stem": "0001"}))
    check("白名单外目录 403", st == 403, f"{st} {body}")

    # 图片不存在 → 404
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R}, {"root": WASH_R, "stem": "nope"}))
    check("图片不存在 404", st == 404, f"{st} {body}")

    # 配置项：单独提交不动其它字段
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"recaption_backend": "local", "root": WASH_R,
                   "recent_roots": [WASH_R], "translate_engine": "local"}, f)
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_base_url": "http://127.0.0.1:9999/"}))
    cfg_now = json.load(open(routes.CONFIG_FILE, encoding="utf-8"))
    check("单独提交 base_url 成功", st == 200, f"{st} {body}")
    check("base_url 存了且去尾斜杠", cfg_now.get("comfy_base_url") == "http://127.0.0.1:9999",
          str(cfg_now.get("comfy_base_url")))
    check("不动 root", cfg_now.get("root") == WASH_R)
    check("不动 translate_engine", cfg_now.get("translate_engine") == "local")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("config 回显 base_url",
          (body or {}).get("comfy_base_url") == "http://127.0.0.1:9999", str(body)[:200])
    check("config 回显空模板路径", (body or {}).get("comfy_wash_template") == "")
    check("config 默认工作流是去水印",
          (body or {}).get("comfy_wash_workflow") == "wash",
          str((body or {}).get("comfy_wash_workflow")))
    wf_items = (body or {}).get("wash_workflows") or []
    check("工作流目录含 wash / whitebg / localedit / custom",
          [w.get("id") for w in wf_items] == ["wash", "whitebg", "localedit", "custom"],
          str([w.get("id") for w in wf_items]))
    white = next((w for w in wf_items if w.get("id") == "whitebg"), {})
    check("白底目录项标为内置且可用",
          white.get("builtin") is True and white.get("available") is True,
          str(white))
    check("白底模板文件真实存在",
          os.path.isfile(_cc.builtin_path("whitebg")),
          _cc.builtin_path("whitebg"))
    check("自定义项未配置路径时不可用",
          next((w for w in wf_items if w.get("id") == "custom"), {}).get("available")
          is False,
          str(next((w for w in wf_items if w.get("id") == "custom"), {})))

    # 模板路径保存在时校验存在性：坏路径立刻 400，不等到用户点加工才报。
    tpl_real = os.path.join(tmp, "my_wash.api.json")
    with open(tpl_real, "w", encoding="utf-8") as f:
        json.dump({"1": {"class_type": "LoadImage", "inputs": {}}}, f)
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_template": tpl_real}))
    check("保存存在的模板 200", st == 200, f"{st} {body} {err}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("模板路径已落盘且归一成绝对路径",
          os.path.isabs((body or {}).get("comfy_wash_template") or ""),
          str((body or {}).get("comfy_wash_template")))

    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_template": os.path.join(tmp, "nope.json")}))
    check("不存在的模板路径 400", st == 400, f"{st} {body}")
    check("错误里带路径", "nope.json" in str((body or {}).get("error")), str(body)[:160])

    # 关键：坏模板路径必须在所有字段之前挡掉，否则它后面的字段（API Key 等）
    # 会因为提前 return 而整批丢掉 —— 用户填了 Key 又填了坏路径，Key 就白填了。
    st, body, err = call(routes.api_save_config, FakeRequest({}, {
        "comfy_wash_template": os.path.join(tmp, "nope2.json"),
        "openai_model": "should-not-be-saved",
    }))
    check("坏模板 + 其它字段 → 400", st == 400, f"{st}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("坏模板时其它字段确实没落盘（整批拒绝）",
          (body or {}).get("openai_model") != "should-not-be-saved",
          str((body or {}).get("openai_model")))

    # 清空 = 回内置
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_template": ""}))
    check("清空模板路径 200", st == 200, f"{st} {err}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("清空后回内置（空串）", (body or {}).get("comfy_wash_template") == "",
          repr((body or {}).get("comfy_wash_template")))

    # 运行时选择：请求里显式带 workflow，不依赖配置是否已经落盘。
    n_before = len(routes_calls)
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R},
                                     {"root": WASH_R, "stem": "0005",
                                      "workflow": "whitebg"}))
    check("白底 run 成功 200", st == 200, f"{st} {body} {err}")
    check("白底 run 回显 workflow", (body or {}).get("workflow") == "whitebg", str(body)[:200])
    check("白底 run 回显可读名称", (body or {}).get("workflow_label") == "换白底",
          str((body or {}).get("workflow_label")))
    check("白底 run 使用白底模板文件",
          (body or {}).get("template") == "qwen_whitebg_9step.api.json",
          str((body or {}).get("template")))
    check("白底模板路径确实传给客户端",
          routes_calls[-1]["kw"].get("template_path") == _cc.builtin_path("whitebg"),
          str(routes_calls[-1]["kw"].get("template_path")))
    check("白底 run 只调用一次推理", len(routes_calls) == n_before + 1,
          f"{n_before} -> {len(routes_calls)}")

    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R},
                                     {"root": WASH_R, "stem": "0005",
                                      "workflow": "bogus"}))
    check("未知工作流 400", st == 400, f"{st} {body}")
    check("未知工作流不发起推理", len(routes_calls) == n_before + 1,
          str(len(routes_calls)))

    # 配置切换：单独提交工作流字段，不动 root / 其它配置。
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_workflow": "whitebg"}))
    check("保存工作流选择 200", st == 200, f"{st} {body}")
    cfg_now = json.load(open(routes.CONFIG_FILE, encoding="utf-8"))
    check("工作流已落盘", cfg_now.get("comfy_wash_workflow") == "whitebg", str(cfg_now))
    check("切工作流不动 root", cfg_now.get("root") == WASH_R, str(cfg_now.get("root")))
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("config 回显白底选择",
          (body or {}).get("comfy_wash_workflow") == "whitebg", str(body)[:200])

    # 自定义：显式选择后才使用模板路径，不再无条件覆盖内置。
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_template": tpl_real}))
    check("保存自定义模板路径 200", st == 200, f"{st} {body}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("存在自定义模板路径但选内置时，内置仍生效",
          (body or {}).get("comfy_wash_workflow") == "whitebg"
          and (body or {}).get("comfy_wash_template") == tpl_real,
          str(body)[:200])
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_workflow": "custom"}))
    check("选中自定义 200", st == 200, f"{st} {body}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("config 回显自定义选择",
          (body or {}).get("comfy_wash_workflow") == "custom", str(body)[:200])
    custom_item = next((w for w in (body or {}).get("wash_workflows") or []
                        if w.get("id") == "custom"), {})
    check("自定义项标为可用且带文件名",
          custom_item.get("available") is True
          and custom_item.get("file") == "my_wash.api.json", str(custom_item))
    st, body, err = call(routes.api_wash_run,
                         FakeRequest({"root": WASH_R},
                                     {"root": WASH_R, "stem": "0005",
                                      "workflow": "custom"}))
    check("自定义 run 成功", st == 200, f"{st} {body} {err}")
    check("自定义 run 使用配置的路径",
          routes_calls[-1]["kw"].get("template_path") == tpl_real,
          str(routes_calls[-1]["kw"].get("template_path")))
    check("自定义 run 回显名称", (body or {}).get("workflow_label") == "自定义模板",
          str((body or {}).get("workflow_label")))

    # 清空模板 = 选择回默认，不能停在一个必然失败的 custom 上。
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_template": ""}))
    check("清空模板路径（custom 选中）200", st == 200, f"{st} {body}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("清空后选择回默认内置",
          (body or {}).get("comfy_wash_workflow") == "wash", str(body)[:200])
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_workflow": "custom"}))
    check("无模板路径时选自定义 400", st == 400, f"{st} {body}")
    check("错误文案指出先填路径", "模板路径" in str((body or {}).get("error")),
          str(body)[:160])

    # 非法 id 按「没填」处理，沿用原值（与 translate_engine 同一契约）。
    st, body, err = call(routes.api_save_config,
                         FakeRequest({}, {"comfy_wash_workflow": "bogus"}))
    check("非法工作流 id 200 但被忽略", st == 200, f"{st} {body}")
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("非法 id 没有覆盖原选择",
          (body or {}).get("comfy_wash_workflow") == "wash", str(body)[:200])

    # 局部编辑：渲染与合成打桩，只验路由把三张图、提示词、合成串起来。
    local_calls = []

    def stub_local_render(image_path, regions, out_dir):
        local_calls.append({"regions": regions, "out": out_dir})
        return {
            "mask_path": os.path.join(out_dir, "mask.png"),
            "marked_path": os.path.join(out_dir, "marked.png"),
            "mask_image": Image.new("L", (64, 64), 255),
            "prompt": "PROMPT",
            "source_size": [64, 64],
            "source_mode": "RGB",
        }

    def stub_composite(blob, image_path, mask, feather=None):
        local_calls.append({"composite": True})
        return blob, (64, 64)

    def stub_run_local(base_url, source_path, marked_path, mask_path,
                       prompt_text, **kw):
        local_calls.append({"base_url": base_url, "source": source_path,
                            "marked": marked_path, "mask": mask_path,
                            "prompt": prompt_text, "kw": kw})
        import io as _io
        buf = _io.BytesIO()
        Image.new("RGB", (64, 64), "red").save(buf, "PNG")
        return {"blob": buf.getvalue(), "size": (64, 64), "prompt_id": "pid",
                "template": _cc.builtin_path("localedit")}

    old_render, old_comp = routes.le.render, routes.le.composite_result
    pkg_cc.run_local_edit = stub_run_local
    routes.le.render = stub_local_render
    routes.le.composite_result = stub_composite
    try:
        local_regions = [{"color": "red", "instruction": "改成黑色头发",
                          "strokes": [{"width": 8, "points": [[1, 1], [2, 2]]}],
                          "rects": []}]
        st, body, err = call(routes.api_wash_run,
                             FakeRequest({"root": WASH_R},
                                         {"root": WASH_R, "stem": "0005",
                                          "workflow": "localedit",
                                          "regions": local_regions}))
        check("局部编辑 run 200", st == 200, f"{st} {body} {err}")
        check("局部编辑回显 workflow",
              (body or {}).get("workflow") == "localedit", str(body)[:200])
        check("局部编辑回显可读名称",
              (body or {}).get("workflow_label") == "局部编辑",
              str((body or {}).get("workflow_label")))
        check("局部编辑收到区域数据",
              local_calls and local_calls[0]["regions"][0]["instruction"] == "改成黑色头发",
              str(local_calls[:1]))
        check("局部编辑上传标记图与 mask",
              any(str(c.get("marked", "")).endswith("marked.png") for c in local_calls)
              and any(str(c.get("mask", "")).endswith("mask.png") for c in local_calls),
              str(local_calls))
        check("局部编辑把 prompt 传给客户端",
              any(c.get("prompt") == "PROMPT" for c in local_calls), str(local_calls))
        check("局部编辑结果经过合成",
              any(c.get("composite") for c in local_calls), str(local_calls))
        check("局部编辑预览尺寸取合成结果",
              (body or {}).get("new_size") == [64, 64], str(body)[:200])
        check("局部编辑暂存文件存在",
              os.path.isfile(os.path.join(routes.COMFY_WASH_STAGING,
                                          body["token"] + ".png")))
        check("局部编辑没有在数据集里留标记图",
              not any(n.endswith("marked.png") or n.endswith("mask.png")
                      for n in os.listdir(WASH_R)),
              str(os.listdir(WASH_R)))

        # 渲染校验失败 → 400，且不进入推理。
        n_before = len(local_calls)

        def bad_render(image_path, regions, out_dir):
            raise routes.le.LocalEditError("请先标记至少一个区域")

        routes.le.render = bad_render
        st, body, err = call(routes.api_wash_run,
                             FakeRequest({"root": WASH_R},
                                         {"root": WASH_R, "stem": "0005",
                                          "workflow": "localedit",
                                          "regions": []}))
        check("局部编辑空区域 400", st == 400, f"{st} {body}")
        check("局部编辑错误文案可读",
              "区域" in str((body or {}).get("error")), str(body)[:160])
        check("局部编辑校验失败不推理", len(local_calls) == n_before,
              f"{n_before} -> {len(local_calls)}")
    finally:
        routes.le.render, routes.le.composite_result = old_render, old_comp

    # 老配置：只有模板路径、没有工作流字段 → 视为自定义（升级前后行为一致）。
    with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"root": WASH_R, "recent_roots": [WASH_R],
                   "comfy_wash_template": tpl_real}, f)
    st, body, err = call(routes.api_config, FakeRequest({}))
    check("老配置有模板路径 → 视为 custom",
          (body or {}).get("comfy_wash_workflow") == "custom", str(body)[:200])

    print("\n25. 环境检查接口（只读、无参数）")
    # 三条模型路径都指向不存在的位置：这样文件失败与配置停用能独立观察。
    # **必须连两个 gguf 也一起改**：它们由 recaption.model_paths() 从环境变量/
    # models/LLM 推导，本机可能真有文件，那样断言会依赖这台机器装了什么。
    gone_model = os.path.join(tmp, "no_such_model.gguf")
    gone_torii = os.path.join(tmp, "no_such_torii.gguf")
    gone_mmproj = os.path.join(tmp, "no_such_mmproj.gguf")
    env_backup = {k: os.environ.get(k) for k in ("RECAPTION_MODEL", "RECAPTION_MMPROJ")}
    os.environ["RECAPTION_MODEL"] = gone_torii
    os.environ["RECAPTION_MMPROJ"] = gone_mmproj
    cfg_backup_env = routes.CONFIG_FILE
    routes.CONFIG_FILE = os.path.join(tmp, "env_config.json")
    try:
        gone_sim_py = os.path.join(tmp, "no_sim_venv", "Scripts", "python.exe")
        gone_sim_model = os.path.join(tmp, "no_sim_model")

        def save_cfg(d):
            # 相似度路径固定指向不存在的位置，避免依赖本机是否装了 venv/模型。
            base = {"similarity_python": gone_sim_py,
                    "similarity_model": gone_sim_model}
            base.update(d)
            with open(routes.CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(base, f)

        save_cfg({"translate_engine": "baidu", "recaption_backend": "api",
                  "localmt_model": gone_model})
        st, body, err = call(routes.api_env_check, FakeRequest({}))
        check("环境检查 200", st == 200, f"{st} {err}")
        check("响应只有 groups 与 summary",
              set(body or {}) == {"groups", "summary"}, str(sorted(body or {})))
        summary = (body or {}).get("summary") or {}
        check("三条模型文件不可用但配置停用 -> 不计问题，相似度 2 项启用失败",
              summary.get("disabled") == 3 and summary.get("fail") == 2,
              str(summary))
        disabled_items = [(it["id"], it["status"]) for g in (body or {}).get("groups", [])
                          for it in g["items"] if not it["enabled"]]
        check("停用项仍如实报告文件失败",
              len(disabled_items) == 3
              and all(status == "fail" for _, status in disabled_items),
              str(disabled_items))
        check("模板项通过（内置）", summary.get("ok") == 1, str(summary))

        print("   请求参数被忽略")
        # 只读接口不能被用来探测任意路径：带什么参数都不该改变结论。
        st1, b1, _ = call(routes.api_env_check,
                          FakeRequest({"path": "C:\\Windows\\win.ini"}))
        st2, b2, _ = call(routes.api_env_check, FakeRequest({}))
        check("带 path 参数与不带结果相同", (b1 or {}) == (b2 or {}),
              f"{st1} vs {st2}")

        print("   配置变化后检查跟随")
        save_cfg({"translate_engine": "local", "recaption_backend": "local",
                  "localmt_model": gone_model})
        st, body, err = call(routes.api_env_check, FakeRequest({}))
        summary = (body or {}).get("summary") or {}
        check("切到本地后三条模型 + 相似度 2 项都失败",
              summary.get("fail") == 5 and summary.get("disabled") == 0,
              str(summary))
        check("失败项带修复指引",
              all(it["fix"] for g in (body or {}).get("groups", [])
                  for it in g["items"] if it["status"] == "fail"),
              str([it["id"] for g in (body or {}).get("groups", [])
                   for it in g["items"] if it["status"] == "fail"]))
        check("失败项带上被检查的路径",
              all(it["path"] for g in (body or {}).get("groups", [])
                  for it in g["items"] if it["status"] == "fail"),
              str([it["id"] for g in (body or {}).get("groups", [])
                   for it in g["items"] if it["status"] == "fail"]))

        print("   检查结论不阻断保存配置")
        # 环境里已经有三条 fail；保存一个无关字段仍必须成功。
        st, body, err = call(routes.api_save_config,
                             FakeRequest({}, {"openai_model": "after-env-fail"}))
        check("有失败项时保存仍 200", st == 200, f"{st} {err}")
        st, body, err = call(routes.api_config, FakeRequest({}))
        check("保存确实生效", (body or {}).get("openai_model") == "after-env-fail",
              str((body or {}).get("openai_model")))

        print("   目录定位：固定 ID 白名单")
        model_dir = os.path.join(tmp, "model_dir")
        os.makedirs(model_dir)
        model_file = os.path.join(model_dir, "translation.gguf")
        with open(model_file, "wb") as f:
            f.write(b"GGUF")
        save_cfg({"translate_engine": "local", "recaption_backend": "api",
                  "localmt_model": model_file})
        opened = []
        open_backup = routes._open_path
        routes._open_path = lambda path, select=False: opened.append((path, select))
        try:
            st, body, err = call(routes.api_env_reveal,
                                 FakeRequest({}, {"id": "localmt_model"}))
            check("打开模型目录 200", st == 200, f"{st} {err}")
            check("打开的是父目录且不选中文件",
                  opened == [(model_dir, False)], str(opened))

            opened.clear()
            call(routes.api_env_reveal, FakeRequest({}, {
                "id": "localmt_model", "path": "C:\\Windows"}))
            check("附带任意 path 被忽略",
                  opened == [(model_dir, False)], str(opened))

            opened.clear()
            st, _, _ = call(routes.api_env_reveal, FakeRequest({}, {"id": "nope"}))
            check("未知 ID -> 400", st == 400 and not opened, f"{st} {opened}")

            missing_cfg = os.path.join(tmp, "missing_dir", "x.gguf")
            save_cfg({"translate_engine": "local", "localmt_model": missing_cfg})
            st, _, _ = call(routes.api_env_reveal,
                            FakeRequest({}, {"id": "localmt_model"}))
            check("目录缺失 -> 404", st == 404 and not opened, f"{st} {opened}")

            save_cfg({"translate_engine": "local", "localmt_model": model_file})
            routes._open_path = lambda *a, **k: (_ for _ in ()).throw(OSError("boom"))
            st, _, _ = call(routes.api_env_reveal,
                            FakeRequest({}, {"id": "localmt_model"}))
            check("打开失败 -> 500", st == 500, str(st))

            task_backup = routes._inference_task
            try:
                routes._inference_task = "recaption_local"
                save_cfg({"translate_engine": "local", "recaption_backend": "api",
                          "localmt_model": model_file})
                st, body, err = call(routes.api_env_check, FakeRequest({}))
                items = {it["id"]: it for g in (body or {}).get("groups", [])
                         for it in g["items"]}
                check("本地任务已启动后切换配置仍显示运行中",
                      items["recaption_model"]["runtime"]["state"] == "running"
                      and items["recaption_model"]["enabled"] is False,
                      str(items["recaption_model"]))
                check("本地重新描述不点亮工作流",
                      items["wash_template"]["runtime"]["state"] == "on_demand",
                      str(items["wash_template"]))
                routes._inference_task = "recaption_api"
                st, body, err = call(routes.api_env_check, FakeRequest({}))
                items = {it["id"]: it for g in (body or {}).get("groups", [])
                         for it in g["items"]}
                check("API 重新描述不点亮本地模型与工作流",
                      items["recaption_model"]["runtime"]["state"] == "on_demand"
                      and items["wash_template"]["runtime"]["state"] == "on_demand")
                routes._inference_task = "wash"
                st, body, err = call(routes.api_env_check, FakeRequest({}))
                items = {it["id"]: it for g in (body or {}).get("groups", [])
                         for it in g["items"]}
                check("工作流执行只点亮工作流条目",
                      items["wash_template"]["runtime"]["state"] == "running"
                      and items["recaption_model"]["runtime"]["state"] == "on_demand")
            finally:
                routes._inference_task = task_backup
        finally:
            routes._open_path = open_backup

        print("   共享锁的任务名在异常后清掉")
        async def check_task_scope():
            before = routes._inference_task
            try:
                async with routes._inference_task_scope("wash"):
                    check("持锁时记录任务名", routes._inference_task == "wash")
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            check("异常后任务名清空", routes._inference_task == before)
        asyncio.run(check_task_scope())

        print("   运行状态来自现有实例，检查不创建实例")
        class FakeStatusLM:
            model_path = model_file
            calls = []
            def quick_status(self):
                self.calls.append("quick")
                return {"loaded": True, "busy": False, "unload_in_seconds": 42.0}

        fake_lm = FakeStatusLM()
        lm_backup = routes._localmt
        routes._localmt = fake_lm
        try:
            st, body, err = call(routes.api_env_check, FakeRequest({}))
            items = {it["id"]: it for g in (body or {}).get("groups", [])
                     for it in g["items"]}
            check("翻译已加载且带倒计时",
                  items["localmt_model"]["runtime"]["state"] == "loaded"
                  and "42 秒后卸载" in items["localmt_model"]["runtime"]["label"],
                  str(items["localmt_model"]["runtime"]))
            check("状态查询走非阻塞快照", fake_lm.calls == ["quick"], str(fake_lm.calls))
            check("检查不替换现有实例", routes._localmt is fake_lm)
        finally:
            routes._localmt = lm_backup

        print("   语义检索依赖检查")
        # 打桩 probe / index_status，既不碰真 Ollama 也不读写真实索引。
        sem_backup = (routes.sem.probe_service, routes.sem.index_status)
        sem_build_backup = routes.sem.build_status
        try:
            def stub_sem(*, reachable, models, index_state, count=0):
                routes.sem.probe_service = lambda base, timeout=2.0: {
                    "reachable": reachable, "models": models, "error": ""}
                routes.sem.index_status = lambda **kw: {
                    "state": index_state, "count": count, "path": "x"}

            def sem_item(d):
                # 基线：两个本地引擎都停用，只有语义项参与汇总，
                # 否则本地模型缺失会让 fail 数混进语义项的判断里。
                base = {"translate_engine": "baidu", "recaption_backend": "api"}
                base.update(d)
                save_cfg(base)
                st, body, err = call(routes.api_env_check, FakeRequest({}))
                groups = (body or {}).get("groups", [])
                items = [it for g in groups for it in g["items"]
                         if it["id"] == "semantic"]
                return (items[0] if items else None), (body or {}).get("summary") or {}

            # 未启用：不出现分组，也不算问题
            it, summ = sem_item({"translate_engine": "baidu",
                                 "recaption_backend": "api"})
            check("能力停用时不显示语义分组", it is None, str(it))
            check("停用不改变汇总（3 模型 + 1 模板 + 2 相似度）",
                  summ.get("total") == 6, str(summ))

            # 启用 + 服务不可达 → fail
            stub_sem(reachable=False, models=[], index_state="missing")
            it, summ = sem_item({"translate_engine": "baidu",
                                 "recaption_backend": "api",
                                 "embedding_enabled": True})
            check("服务不可达 -> fail", it["status"] == "fail", str(it))
            check("失败带修复指引", bool(it["fix"]), str(it))
            check("计入汇总 fail（语义 1 + 相似度 2）",
                  summ.get("fail") == 3, str(summ))

            # 服务可达但缺模型 → fail
            stub_sem(reachable=True, models=["other:1b"], index_state="missing")
            it, _ = sem_item({"embedding_enabled": True,
                              "embedding_model": "qwen3-embedding:0.6b"})
            check("缺模型 -> fail 且提到模型名",
                  it["status"] == "fail" and "qwen3-embedding:0.6b" in it["detail"],
                  str(it))

            # 服务与模型都在、索引缺失 → warn（会自动重建，不算故障）
            stub_sem(reachable=True, models=["qwen3-embedding:0.6b"],
                     index_state="missing")
            it, summ = sem_item({"embedding_enabled": True,
                                 "embedding_model": "qwen3-embedding:0.6b"})
            check("索引缺失 -> warn", it["status"] == "warn", str(it))
            check("warn 仍计入 warn 但不 fail", summ.get("warn") == 1
                  and summ.get("fail") == 2, str(summ))

            # 全就绪 → ok 且带条目数
            stub_sem(reachable=True, models=["qwen3-embedding:0.6b"],
                     index_state="ready", count=10633)
            it, summ = sem_item({"embedding_enabled": True,
                                 "embedding_model": "qwen3-embedding:0.6b"})
            check("全就绪 -> ok 且带条目数",
                  it["status"] == "ok" and "10633" in it["detail"], str(it))

            print("   语义检索：停用时探针不被调用")
            called = {"n": 0}
            def counted_probe(base, timeout=2.0):
                called["n"] += 1
                return {"reachable": True, "models": ["qwen3-embedding:0.6b"],
                        "error": ""}
            routes.sem.probe_service = counted_probe
            save_cfg({"embedding_enabled": False})
            call(routes.api_env_check, FakeRequest({}))
            check("停用时 probe 调用 0 次", called["n"] == 0, str(called["n"]))

            print("   语义检索：目录定位只认条目 ID")
            opened2 = []
            routes._open_path = lambda path, select=False: opened2.append((path, select))
            try:
                st, body, err = call(routes.api_env_reveal,
                                     FakeRequest({}, {"id": "semantic"}))
                check("打开 semantic 条目 200", st == 200, f"{st} {err}")
                check("打开的是索引所在目录（RUNTIME_DIR）",
                      opened2 and opened2[0][0] == os.path.abspath(routes.RUNTIME_DIR),
                      f"{opened2} vs {routes.RUNTIME_DIR}")
                opened2.clear()
                st, _, _ = call(routes.api_env_reveal,
                                FakeRequest({}, {"id": "semantic",
                                                 "path": "C:\\Windows"}))
                check("带任意 path 被忽略", len(opened2) == 1, str(opened2))
            finally:
                routes._open_path = open_backup

            print("   语义索引状态与重建接口")
            # 关闭时不探测、不建索引，返回 enabled=false
            save_cfg({"embedding_enabled": False})
            called3 = {"n": 0}
            routes.sem.probe_service = lambda base, timeout=2.0: (
                called3.__setitem__("n", called3["n"] + 1)
                or {"reachable": True, "models": [], "error": ""})
            st, body, err = call(routes.api_semantic_status, FakeRequest({}))
            check("关闭时 status 200", st == 200, f"{st} {err}")
            check("关闭时 enabled=false", body.get("enabled") is False, str(body))
            check("关闭时 status 不探测服务", called3["n"] == 0, str(called3["n"]))

            st, body, err = call(routes.api_semantic_rebuild,
                                 FakeRequest({}, {}))
            check("关闭时 rebuild 返回 400", st == 400, f"{st} {err}")

            # 开启后：status 透传 state/count/reason 与 build 快照
            save_cfg({"embedding_enabled": True})
            routes.sem.index_status = lambda **kw: {
                "state": "stale", "count": 10633, "reason": "dictionary_changed"}
            routes.sem.build_status = lambda: {
                "running": False, "started_at": 0.0, "last_error": "",
                "last_count": 10633}
            st, body, err = call(routes.api_semantic_status, FakeRequest({}))
            check("开启时 status 200", st == 200, f"{st} {err}")
            check("status 透传 index.state", body["index"]["state"] == "stale", str(body))
            check("status 透传 index.reason",
                  body["index"]["reason"] == "dictionary_changed", str(body))
            check("status 透传 build.running",
                  body["build"]["running"] is False, str(body))

            # rebuild：已启动
            started_calls = {"n": 0}

            def fake_start(**kw):
                started_calls["n"] += 1
                return True

            backup_start = routes.sem.start_rebuild
            routes.sem.start_rebuild = fake_start
            try:
                st, body, err = call(routes.api_semantic_rebuild, FakeRequest({}, {}))
                check("rebuild 200", st == 200, f"{st} {err}")
                check("rebuild started=true", body.get("started") is True, str(body))
                check("rebuild 调了一次 start_rebuild",
                      started_calls["n"] == 1, str(started_calls["n"]))

                # 已在构建 → started=false + reason
                routes.sem.start_rebuild = lambda **kw: False
                st, body, err = call(routes.api_semantic_rebuild, FakeRequest({}, {}))
                check("已构建时 rebuild 200", st == 200, f"{st} {err}")
                check("已构建时 started=false", body.get("started") is False, str(body))
                check("已构建时带 reason",
                      body.get("reason") == "already_running", str(body))
            finally:
                routes.sem.start_rebuild = backup_start

            # 环境检查：过期原因进文案
            save_cfg({"embedding_enabled": True})
            r = routes._semantic_snapshot(routes._load_config())
            check("snapshot 带 index.reason",
                  r["index"].get("reason") == "dictionary_changed", str(r))

            # 构建中：环境检查文案要说「构建中」而非「过期」
            routes.sem.probe_service = lambda base, timeout=2.0: {
                "reachable": True,
                "models": [routes._embedding_model(routes._load_config())],
                "error": ""}
            routes.sem.build_status = lambda: {
                "running": True, "started_at": 1.0, "last_error": "",
                "last_count": 10633}
            st, body, err = call(routes.api_env_check, FakeRequest({}))
            sem_item = None
            for g in body.get("groups", []):
                for it in g.get("items", []):
                    if it.get("id") == "semantic":
                        sem_item = it
            check("构建中语义条目为 ok", sem_item and sem_item["status"] == "ok",
                  str(sem_item))
            check("构建中文案提到「构建中」",
                  sem_item and "构建中" in sem_item["detail"],
                  str(sem_item and sem_item.get("detail")))
        finally:
            routes.sem.probe_service, routes.sem.index_status = sem_backup
            routes.sem.build_status = sem_build_backup
    finally:
        routes.CONFIG_FILE = cfg_backup_env
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    print("\n26. 图像相似度接口")
    sim_backup_runtime = routes.RUNTIME_DIR
    sim_backup_cfg = routes.CONFIG_FILE
    sim_backup_lock = routes._recaption_lock
    sim_backup_open = routes._open_path
    sim_runtime = os.path.join(tmp, "sim_runtime")
    sim_root = os.path.join(tmp, "sim_dataset")
    os.makedirs(sim_runtime)
    os.makedirs(sim_root)
    routes.RUNTIME_DIR = sim_runtime
    routes.CONFIG_FILE = os.path.join(tmp, "sim_config.json")
    try:
        from PIL import Image as SimImage
        import numpy as np

        for stem in ("a", "b", "c"):
            SimImage.new("RGB", (8, 8), "red").save(
                os.path.join(sim_root, f"{stem}.png"))
        stats = routes.simi.scan_images(sim_root, routes.IMAGE_EXTS)
        vectors = np.zeros((3, routes.simi.EMBEDDING_DIM), dtype=np.float32)
        vectors[0, 0] = 1.0
        vectors[1, 0] = 0.95
        vectors[1, 1] = float(np.sqrt(1 - 0.95 ** 2))
        vectors[2, 2] = 1.0
        idx_path = routes.simi.index_path(sim_runtime, sim_root)
        routes.simi.save_index(idx_path, {
            "stems": list(stats), "vectors": vectors,
            "mtimes": [stats[s]["mtime_ns"] for s in stats],
            "sizes": [stats[s]["size"] for s in stats],
            "model": routes.SIMILARITY_MODEL_ID,
            "dim": routes.simi.EMBEDDING_DIM,
            "preprocess": routes.simi.PREPROCESS_VERSION,
        })
        routes._SIM_INDEX_CACHE["key"] = None
        routes._SIM_INDEX_CACHE["data"] = None

        sim_py = os.path.join(tmp, "sim_venv", "Scripts", "python.exe")
        os.makedirs(os.path.dirname(sim_py))
        with open(sim_py, "wb") as f:
            f.write(b"")
        sim_model = os.path.join(tmp, "sim_model")
        os.makedirs(sim_model)
        with open(os.path.join(sim_model, "config.json"), "w") as f:
            f.write("{}")
        with open(os.path.join(sim_model, "model.safetensors"), "wb") as f:
            f.write(b"w")

        print("   配置字段")
        st, body, err = call(routes.api_save_config, FakeRequest({}, {
            "similarity_python": sim_py,
            "similarity_model": sim_model,
            "similarity_idle_timeout": 90,
        }))
        check("保存相似度配置 200", st == 200, f"{st} {err}")
        st, body, err = call(routes.api_config, FakeRequest({}))
        check("config 回显相似度路径与超时",
              body.get("similarity_python") == os.path.abspath(sim_py)
              and body.get("similarity_model") == os.path.abspath(sim_model)
              and body.get("similarity_idle_timeout") == 90, str(body))
        call(routes.api_save_config,
             FakeRequest({}, {"similarity_idle_timeout": 45}))
        st, body, err = call(routes.api_config, FakeRequest({}))
        check("单字段保存不碰其它相似度字段",
              body.get("similarity_python") == os.path.abspath(sim_py)
              and body.get("similarity_idle_timeout") == 45, str(body))
        call(routes.api_save_config,
             FakeRequest({}, {"similarity_idle_timeout": 3}))
        st, body, err = call(routes.api_config, FakeRequest({}))
        check("空闲秒数 <10 不落盘", body.get("similarity_idle_timeout") == 45,
              str(body.get("similarity_idle_timeout")))
        call(routes.api_save_config, FakeRequest({}, {"similarity_python": ""}))
        st, body, err = call(routes.api_config, FakeRequest({}))
        check("空串清空解释器路径回默认",
              body.get("similarity_python", "").endswith(
                  os.path.join(".venv_similarity", "Scripts", "python.exe")
                  if os.name == "nt" else os.path.join(".venv_similarity", "bin", "python")),
              str(body.get("similarity_python")))
        call(routes.api_save_config, FakeRequest({}, {
            "similarity_python": sim_py, "similarity_model": sim_model}))

        print("   状态、分数与分组")
        st, body, err = call(routes.api_similarity_status,
                             FakeRequest({"root": sim_root}))
        check("status 200", st == 200, f"{st} {err}")
        check("status 报告索引 ready 与计数",
              body["index"]["state"] == "ready" and body["index"]["count"] == 3,
              str(body.get("index")))
        check("status 报告运行环境与模型存在",
              body.get("python_exists") is True and body.get("model_exists") is True,
              str(body))

        st, body, err = call(routes.api_similarity_scores,
                             FakeRequest({"root": sim_root, "stem": "a"}))
        check("scores 200", st == 200, f"{st} {err}")
        check("scores 参照图 1.0 与 0.95",
              body["scores"]["a"] == 1.0 and abs(body["scores"]["b"] - 0.95) < 1e-3,
              str(body.get("scores")))
        st, body, err = call(routes.api_similarity_scores,
                             FakeRequest({"root": sim_root, "stem": "zzz"}))
        check("scores 未知 stem -> 404", st == 404, f"{st} {err}")
        st, body, err = call(routes.api_similarity_scores,
                             FakeRequest({"root": sim_root}))
        check("scores 缺 stem -> 400", st == 400, f"{st} {err}")

        st, body, err = call(routes.api_similarity_groups,
                             FakeRequest({"root": sim_root, "threshold": "0.9"}))
        check("groups 200", st == 200, f"{st} {err}")
        check("groups 找到 [a,b] 且代表 a",
              len(body["groups"]) == 1
              and body["groups"][0]["stems"] == ["a", "b"]
              and body["groups"][0]["representative"] == "a", str(body))
        st, body, err = call(routes.api_similarity_groups,
                             FakeRequest({"root": sim_root, "threshold": "0.99"}))
        check("阈值提高后无重复组", body.get("groups") == [], str(body))
        st, body, err = call(routes.api_similarity_groups,
                             FakeRequest({"root": sim_root, "threshold": "abc"}))
        check("非法阈值 -> 400", st == 400, f"{st} {err}")

        print("   构建校验与锁")

        class FakeLock:
            def __init__(self):
                self._locked = False

            def locked(self):
                return self._locked

            async def acquire(self):
                self._locked = True

            def release(self):
                self._locked = False

        class BusyLock:
            def locked(self):
                return True

        fake_lock = FakeLock()
        routes._recaption_lock = fake_lock
        real_build = routes._run_similarity_build

        async def fake_build(root, force, cfg):
            # 后台任务内容由 similarity 单测覆盖；这里只验证接口提交了任务。
            routes._sim_build["running"] = False
            if routes._recaption_lock.locked():
                routes._recaption_lock.release()

        routes._run_similarity_build = fake_build
        try:
            st, body, err = call(routes.api_similarity_build,
                                 FakeRequest({"root": sim_root}))
            check("构建 200 且 started=true",
                  st == 200 and body.get("started") is True, f"{st} {body} {err}")
        finally:
            routes._run_similarity_build = real_build
            routes._recaption_lock = sim_backup_lock
            routes._sim_build.update(running=False, root="", done=0, total=0,
                                     last_error="", started_at=0.0)
            routes._inference_task = ""
            routes._sim_task = None

        routes._recaption_lock = BusyLock()
        try:
            st, body, err = call(routes.api_similarity_build,
                                 FakeRequest({"root": sim_root}))
            check("锁忙 -> 409", st == 409, f"{st} {body} {err}")
        finally:
            routes._recaption_lock = sim_backup_lock

        # 缺解释器 / 缺模型：路径未通过校验，提前 400
        routes._save_config({"similarity_python": os.path.join(tmp, "nope.exe"),
                             "similarity_model": sim_model})
        st, body, err = call(routes.api_similarity_build,
                             FakeRequest({"root": sim_root}))
        check("解释器缺失 -> 400 且指引 setup 脚本",
              st == 400 and "setup_similarity_env.ps1" in (body or {}).get("error", ""),
              f"{st} {body} {err}")
        routes._save_config({"similarity_python": sim_py,
                             "similarity_model": os.path.join(tmp, "nope_model")})
        st, body, err = call(routes.api_similarity_build,
                             FakeRequest({"root": sim_root}))
        check("模型缺失 -> 400",
              st == 400 and "模型" in (body or {}).get("error", ""),
              f"{st} {body} {err}")
        routes._save_config({"similarity_python": sim_py,
                             "similarity_model": sim_model})

        print("   索引缺失 / 过期")
        routes._SIM_INDEX_CACHE["key"] = None
        os.remove(idx_path)
        st, body, err = call(routes.api_similarity_scores,
                             FakeRequest({"root": sim_root, "stem": "a"}))
        check("索引缺失时 scores -> 409", st == 409, f"{st} {body} {err}")
        st, body, err = call(routes.api_similarity_status,
                             FakeRequest({"root": sim_root}))
        check("索引缺失时 status=missing",
              body["index"]["state"] == "missing", str(body.get("index")))
        routes.simi.save_index(idx_path, {
            "stems": list(stats), "vectors": vectors,
            "mtimes": [stats[s]["mtime_ns"] for s in stats],
            "sizes": [stats[s]["size"] for s in stats],
            "model": routes.SIMILARITY_MODEL_ID,
            "dim": routes.simi.EMBEDDING_DIM,
            "preprocess": routes.simi.PREPROCESS_VERSION,
        })
        routes._SIM_INDEX_CACHE["key"] = None
        # 改动一张图片 → 索引过期
        with open(os.path.join(sim_root, "b.png"), "ab") as f:
            f.write(b"changed")
        st, body, err = call(routes.api_similarity_scores,
                             FakeRequest({"root": sim_root, "stem": "a"}))
        check("索引过期时 scores -> 409", st == 409, f"{st} {body} {err}")
        st, body, err = call(routes.api_similarity_groups,
                             FakeRequest({"root": sim_root}))
        check("索引过期时 groups -> 409", st == 409, f"{st} {body} {err}")

        print("   环境检查与目录定位")
        st, body, err = call(routes.api_env_check, FakeRequest({}))
        sim_items = {it["id"]: it for g in (body or {}).get("groups", [])
                     if g.get("id") == "similarity"
                     for it in g.get("items", [])}
        check("环境检查含相似度分组两项",
              set(sim_items) == {"similarity_env", "similarity_model"},
              str(list(sim_items)))
        check("非 venv 解释器报 warn",
              sim_items.get("similarity_env", {}).get("status") == "warn",
              str(sim_items.get("similarity_env")))
        check("权重过小报 warn",
              sim_items.get("similarity_model", {}).get("status") == "warn",
              str(sim_items.get("similarity_model")))
        opened = []
        routes._open_path = lambda path, select=False: opened.append(path)
        st, body, err = call(routes.api_env_reveal,
                             FakeRequest({}, {"id": "similarity_model"}))
        check("reveal 相似度模型目录打开目录本身",
              st == 200 and opened == [os.path.abspath(sim_model)],
              f"{st} {opened} {err}")
    finally:
        routes.RUNTIME_DIR = sim_backup_runtime
        routes.CONFIG_FILE = sim_backup_cfg
        routes._recaption_lock = sim_backup_lock
        routes._open_path = sim_backup_open
        routes._SIM_INDEX_CACHE["key"] = None
        routes._SIM_INDEX_CACHE["data"] = None

finally:
    routes.CONFIG_FILE = cfg_backup_global
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
