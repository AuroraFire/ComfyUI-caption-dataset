"""Verify recaption.py's pure helpers without loading llama_cpp or torch.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_recaption.py
"""

import importlib.util
import io
import json
import os
import re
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


spec = importlib.util.spec_from_file_location("recaption_under_test",
                                             os.path.join(PKG, "recaption.py"))
rec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rec)

from PIL import Image

tmp = tempfile.mkdtemp(prefix="cd_recaption_")

try:
    print("1. 提示词")
    check("MODE_PROMPTS 恰好两个键",
          set(rec.MODE_PROMPTS.keys()) == {"character", "style"},
          str(list(rec.MODE_PROMPTS.keys())))
    check("character 非空", bool(rec.MODE_PROMPTS.get("character")))
    check("style 非空", bool(rec.MODE_PROMPTS.get("style")))

    check("画风版要求点名物种",
          "name the species" in rec.STYLE_PROMPT.lower())
    check("人物版不要求点名物种",
          "name the species" not in rec.CHARACTER_PROMPT.lower())
    check("人物版禁止点名",
          "never name" in rec.CHARACTER_PROMPT.lower())

    check("SYSTEM_PROMPT 精确匹配",
          rec.SYSTEM_PROMPT == ("You are image captioning expert. "
                                "Describe user's picture according to requested "
                                "format and instructions."),
          repr(rec.SYSTEM_PROMPT))

    print("\n2. build_messages 结构")
    png = os.path.join(tmp, "tiny.png")
    Image.new("RGB", (8, 8), "red").save(png)
    msg = rec.build_messages(rec.MODE_PROMPTS["style"], png)
    check("返回是列表且首条是 system",
          isinstance(msg, list) and len(msg) >= 2 and msg[0].get("role") == "system",
          str(msg[0] if msg else None))
    check("system 内容精确", msg[0]["content"] == rec.SYSTEM_PROMPT)
    check("末条是 user", msg[-1].get("role") == "user")
    content = msg[-1].get("content")
    check("user content 是列表", isinstance(content, list), type(content).__name__)
    check("含 text 块", any(i.get("type") == "text" for i in content))
    img_parts = [i for i in content if i.get("type") == "image_url"]
    check("含 image_url 块", bool(img_parts))
    url = img_parts[0].get("image_url", {}).get("url", "") if img_parts else ""
    check("image_url 是 JPEG data URL", url.startswith("data:image/jpeg;base64,"),
          url[:40])

    print("\n3. load_and_resize")
    big = os.path.join(tmp, "big.png")
    Image.new("RGB", (2000, 1000), "red").save(big)
    jpeg = rec.load_and_resize(big, 1536)
    check("产出 JPEG 头", jpeg[:3] == b"\xff\xd8\xff", repr(jpeg[:8]))
    with Image.open(io.BytesIO(jpeg)) as im:
        check("长边压到 1536", max(im.size) == 1536, str(im.size))

    small = os.path.join(tmp, "small.png")
    Image.new("RGB", (100, 50), "blue").save(small)
    jpeg2 = rec.load_and_resize(small, 1536)
    with Image.open(io.BytesIO(jpeg2)) as im:
        check("小图保持不变", im.size == (100, 50), str(im.size))

    print("\n4. run_recaption dry_run")
    out = os.path.join(tmp, "out.txt")
    rec.run_recaption(small, "style", out, dry_run=True)
    check("dry_run 写出文件", os.path.isfile(out), out)
    text = open(out, encoding="utf-8").read()
    check("dry_run 内容非空", bool(text.strip()), repr(text))

    # env 短路：dry_run 参数为 False，但 RECAPTION_DRY_RUN=1 也要走短路
    out2 = os.path.join(tmp, "out2.txt")
    os.environ["RECAPTION_DRY_RUN"] = "1"
    try:
        rec.run_recaption(small, "character", out2, dry_run=False)
    finally:
        del os.environ["RECAPTION_DRY_RUN"]
    check("env 短路也写出",
          os.path.isfile(out2) and bool(open(out2, encoding="utf-8").read().strip()),
          out2)

    print("\n5. 非法模式")
    try:
        rec.run_recaption(small, "bogus", os.path.join(tmp, "never.txt"),
                          dry_run=True)
        check("非法模式抛 ValueError", False, "没有抛异常")
    except ValueError as e:
        check("非法模式抛 ValueError", True, str(e))

    print("\n5b. model_paths 路径推导")
    # 环境检查（envcheck.py）与推理共用这一处推导。两份各写一份会让
    # 「检查说有文件、跑起来说找不到」这种症状有机会出现，所以这条要守。
    saved_model = os.environ.pop("RECAPTION_MODEL", None)
    saved_mmproj = os.environ.pop("RECAPTION_MMPROJ", None)
    try:
        models_dir = rec._models_dir()
        m, p = rec.model_paths()
        check("两个环境变量都缺时用 models/LLM 约定名",
              m == os.path.join(models_dir, rec.TORIIGATE_MODEL_NAME)
              and p == os.path.join(models_dir, rec.TORIIGATE_MMPROJ_NAME),
              f"{m} | {p}")

        os.environ["RECAPTION_MODEL"] = r"D:\x\custom.gguf"
        os.environ["RECAPTION_MMPROJ"] = r"D:\x\custom_mmproj.gguf"
        m, p = rec.model_paths()
        check("环境变量齐全时原样返回",
              m == r"D:\x\custom.gguf" and p == r"D:\x\custom_mmproj.gguf",
              f"{m} | {p}")

        # 只设一个：另一个单独回退默认，不是两个一起回退
        os.environ.pop("RECAPTION_MMPROJ", None)
        m, p = rec.model_paths()
        check("只设模型时 mmproj 单独回退默认",
              m == r"D:\x\custom.gguf"
              and p == os.path.join(models_dir, rec.TORIIGATE_MMPROJ_NAME),
              f"{m} | {p}")
    finally:
        for k, v in (("RECAPTION_MODEL", saved_model),
                     ("RECAPTION_MMPROJ", saved_mmproj)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    print("\n6. 清洗链（与 ComfyUI-caption-clean 对齐）")
    # 提示词管不住模型：ToriiGate 会以 "The image features..." 开头、命名泄漏、
    # 塞评价句。清洗链 process() 就是 workflow 里 CaptionClean 的那半部分。
    framing = rec.process("The image features a cat girl standing in a field. "
                          "The overall atmosphere is serene and beautiful.",
                          keep_paragraphs=True)
    check("掐掉 The image features 开头",
          not framing.lstrip().lower().startswith("the image"), repr(framing)[:120])
    check("命名泄漏被改写（cat girl）", "cat girl" not in framing.lower(), repr(framing)[:120])

    leak = rec.process("Lucario from the Pokemon franchise stands in a room.",
                       keep_paragraphs=True)
    check("Lucario 被改写为外观描述", "lucario" not in leak.lower(), repr(leak)[:120])

    # 无主语 be 动词句：模型断句时漏主语（"...floor. is one of..."），补 It 保留内容。
    # 注意 process() 有「不足 25 词返回原文」的兜底，所以样例要足够长才能走真实清洗路径。
    fixed = rec.process(
        "In the background, there is a small snail on the tiled floor. "
        "is one of satisfaction, with the character appearing relaxed and "
        "satisfied. The lighting is soft and warm, casting a gentle glow "
        "across the room.",
        keep_paragraphs=True)
    check("无主语 is 句补 It", "It is one of satisfaction" in fixed, repr(fixed)[:200])
    # 疑问句首字母大写，不能误补
    q = rec.prepend_missing_subject("Is that a cat?")
    check("疑问句不补 It", q == "Is that a cat?", repr(q))

    # 回归：INTERPRETIVE 会把主语连限定词一起删掉，留下裸系动词。
    # 「The overall atmosphere」命中两条独立 pattern（the overall + atmosphere），
    # 一次 sub 后变成 "is one of ..."。而 prepend_missing_subject 在删除**之前**
    # 就跑过了，补不上删除后才出现的缺失 —— 上一版就是这么漏掉的。
    # 2026-11-27 在真实数据上发现 7/177 张有这种残句
    # （"...around. is one of intense passion and, captured in..."）。
    # 样例必须超过 25 词，否则会被 process() 的兜底掩盖。
    LONG_PREFIX = (
        "The background is a simple gradient of pink and purple hues, with small "
        "heart shapes floating around the edges of the frame. She wears a dark "
        "collar with a small bell, and her long tail curls behind her.")
    subject_traps = [
        "The overall atmosphere is one of intense passion, captured in a "
        "high-resolution, detailed illustration.",
        "The overall mood is one of satisfaction, with the character appearing relaxed.",
        "The overall tone is highly sexual and explicit, with a clear emphasis.",
        "Her expression is one of satisfaction, with the character appearing relaxed.",
        "The mood is intimate and erotic, with a focus on the interaction.",
        "The composition is one of calm.",
    ]
    bare_verb = re.compile(r"(?:^|[.!?]\s+)(is|are|was|were)\b")
    for trap in subject_traps:
        got = rec.process(LONG_PREFIX + " " + trap, keep_paragraphs=False)
        check(f"主语未被删成裸系动词: {trap[:30]}",
              not bare_verb.search(got), repr(got[-110:]))

    check("salvage 后补 It",
          rec.prepend_missing_subject("is one of intense passion.") ==
          "It is one of intense passion.",
          repr(rec.prepend_missing_subject("is one of intense passion.")))
    check("裸系动词判据",
          rec._starts_with_bare_verb("is one of x") is True
          and rec._starts_with_bare_verb("The mood is fine") is False
          and rec._starts_with_bare_verb("Is that a cat?") is False,
          "bare-verb 判据不对")

    # 回归：INTERPRETIVE 删掉的词若是「a state of / an expression of / full of」
    # 这类结构的唯一宾语，剩下的介词结构就悬空了。
    #   "...on their faces, a state of pleasure." → "...on their faces, a state of."
    # 这是和「裸系动词」同一根因的另一面：单删一个词，不管它的句法位置。
    # 2026-11-27 用户报的就是这句（4 号图）。
    ORPHAN_TRAPS = [
        "They are blushing intensely, with sweat droplets on their faces, a state of pleasure.",
        "They are blushing intensely, with sweat droplets on their faces, in a state of arousal.",
        "Their faces show an expression of pleasure.",
        "They are full of arousal.",
        "They are in a state of ecstasy.",
        "Their bodies are coated in sweat, signs of satisfaction.",
    ]
    dangling = re.compile(r"\b(of|with|in|at|from|for|a|an|the)\s*[.,]")
    for trap in ORPHAN_TRAPS:
        got = rec.process(LONG_PREFIX + " " + trap, keep_paragraphs=False)
        check(f"无悬空介词结构: {trap[:30]}",
              not dangling.search(got), repr(got[-110:]))
        # 修完不能留下没有任何内容的空壳句
        stubs = [x for x in re.split(r"(?<=[.!?])\s+", got)
                 if x.strip() and rec._is_fragment(x)]
        check(f"无空壳残句: {trap[:30]}", not stubs, repr(stubs))

    # _is_fragment 要认出「主语 + 系动词」但没表语的空壳
    check("空壳句判为碎片",
          rec._is_fragment("They are.") is True
          and rec._is_fragment("Their faces show.") is True
          and rec._is_fragment("They are blushing.") is False
          and rec._is_fragment("The lighting is soft.") is False,
          "空壳判定不对")

    # 完整性闸门 _looks_broken：清洗链删词必然留残骸，所有定点补丁都过一遍之后
    # 仍是残句的，整句丢弃，不写进训练数据。
    # 2026-11-27 在 177 张真实字幕上量化：520 句里 19 句真残（3.7%）。
    # 判据设计原则是**只捉无争议的**——误捉（删掉好句子）比漏捉伤害更大。
    print("   完整性闸门 _looks_broken")
    truly_broken = [
        # 裸系动词开头（主语被 INTERPRETIVE 删掉）
        "is one of satisfaction, with the character appearing relaxed.",
        "is highly sexual and explicit, capturing a moment of connection.",
        # 句末悬空连接词/介词
        "her eyes are closed in.",
        "she appears to be in a state of.",
        "the girls lost in the throes of.",
        # 逗号直接接句号
        "her face is flushed with a deep blush,.",
        "trail of fluid leading from the vagina,.",
        # 悬空 and 后接逗号
        "It is one of intense passion and, captured in a detailed illustration.",
        # 及物动词后直接连词（宾语被删）
        "Their faces show, and their bodies are tense.",
        # 冠词/介词残骸（2026-11-27 真实推理输出里发现的三种）
        "She has a, expression, with her tongue out.",
        "The background is minimal, with a wooden texture an indoor setting.",
        "It is one of intimacy, with the characters' body language a and connection.",
        # 空壳
        "They are.",
        "Their faces show.",
    ]
    for s in truly_broken:
        check(f"判为残句: {s[:34]}", rec._looks_broken(s) is True, repr(s))

    # 这些**不能**被判残 —— 都是 177 张里真实存在的正常句子，
    # 或者 v1 审计里踩过的误报形态。
    must_pass = [
        # 纯 tag 行：逗号分隔的短块，没有句法，任何残句检查都不适用。
        # v1 用 [,;]\\s*[.!?] 判逗号句号时，把 tag 里的 "?, " 误判成残句，
        # 差点让整个 tag 文件被清空。这是必须守住的反例。
        "dagasi, 1girl, long hair, blush, open mouth, ?, parted lips, @ @",
        ", ".join(["tag_a", "tag_b", "tag_c", "tag_d", "tag_e", "tag_f"]),
        # 以 around / in 结尾但完全合法的句子（v1 的 around/in 规则误伤）
        "she turns around.",
        "caught mid-walk-in.",
        # 正常散文
        "A furry female character lying on her side on a tiled floor.",
        "In the background, there is a small snail on the tiled floor.",
        "The background is a simple gradient of pink and purple hues.",
        "Vanilla sits next to her, blushing deeply.",
        "Their faces show droplets of sweat, and their bodies are tense.",
        "The lighting is soft and warm.",
        "It is one of intense passion, captured in a high-resolution illustration.",
        "She is holding the large penis with one hand while her tongue is out.",
        # 冠词正常用法不能误伤（新加的三条冠词/介词规则的反例）
        "A cat sits on a mat in the corner.",
        "It is one of joy, a warm feeling spreading through the room.",
        "She has a warm smile and a gentle expression.",
        "The background is minimal, with a wooden texture in an indoor setting.",
        "Her face shows a blush, and a smile plays on her lips.",
    ]
    for s in must_pass:
        check(f"不判为残句: {s[:34]}", rec._looks_broken(s) is False, repr(s))

    # 端到端：残骸来源句经过完整清洗后，输出里不应再有残句
    residue_sources = [
        "The overall atmosphere is one of intense passion and pleasure, captured "
        "in a high-resolution illustration.",
        "Her mouth is open, and she appears to be in a state of ecstasy, with her "
        "eyes half closed and her tongue out.",
        "They are blushing intensely, with sweat droplets on their faces, a state "
        "of pleasure, and their eyes are closed.",
        "She has a deep blush, and her eyes are closed in, and her mouth is open.",
    ]
    residue_prefix = (
        "A female character with pink hair and animal ears lies on a tiled floor. "
        "She wears a dark collar with a small bell, and her long tail curls behind "
        "her. The background is a simple gradient of purple hues.")
    for src in residue_sources:
        got = rec.process(residue_prefix + " " + src, keep_paragraphs=False)
        leftover = [x for x in re.split(r"(?<=[.!?])\s+", got)
                    if x.strip() and rec._looks_broken(x)]
        check(f"清洗后无残句: {src[:30]}", not leftover, repr(leftover))

    # 这些用例**只有闸门能拦**（前面的补丁都不管）：输入本身就是残句，
    # 好句必须原样留下。禁用闸门时这几条会一起变红。
    gate_only = [
        # (输入残句, 必须留下的好句片段, 必须消失的残句片段)
        ("Her eyes are closed in.", "The lighting is soft", "closed in."),
        ("Their faces show.", "She blushes", "faces show."),
        ("The mood is.", "Two girls lie together", "mood is."),
    ]
    for broken_src, must_keep, must_drop in gate_only:
        # 注意拼接要有空格：少了空格两句会粘成
        # "purple hues.Their faces show."，$ 锚点匹配不到句尾，用例就失效了。
        got = rec.process(residue_prefix + " " + broken_src + " " + must_keep + ".",
                          keep_paragraphs=False)
        check(f"闸门丢弃残句: {broken_src}", must_drop not in got, repr(got[-120:]))
        check(f"闸门保留好句: {must_keep}", must_keep in got, repr(got[-120:]))

    # 合法以 around / in 收尾的句子不能因为闸门而丢
    for ok_src, keep in [
        ("She turns around.", "turns around"),
        ("A deer girl stands frozen, caught mid-walk-in.", "mid-walk-in"),
    ]:
        got = rec.process(residue_prefix + " " + ok_src + " Her tail wags softly.",
                          keep_paragraphs=False)
        check(f"闸门不误删合法句: {keep}", keep in got, repr(got[-120:]))


    # 一致性锁定：recaption.py 的清洗链必须和 ComfyUI-caption-clean 的 process()
    # 逐字输出一致，防止将来两边漂移（这是第二份实现，只能靠测试钉住）。
    clean_nodes = os.path.join(
        os.path.dirname(PKG), "ComfyUI-caption-clean", "nodes.py")
    if os.path.isfile(clean_nodes):
        spec2 = importlib.util.spec_from_file_location("caption_clean_under_test",
                                                       clean_nodes)
        cc = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(cc)
        samples = [
            "The image features a lucario with blue fur.",
            "A cat girl sits in a room. The overall atmosphere is cozy and inviting.",
            "Her pose is suggestive, with her tongue sticking out.",
        ]
        for i, s in enumerate(samples):
            got = rec.process(s, keep_paragraphs=False)
            want = cc.process(s, keep_paragraphs=False)
            check(f"清洗链一致 #{i}", got == want,
                  f"\n  recaption: {got!r}\n  caption-clean: {want!r}")
    else:
        print("  跳过一致性对比（找不到 ComfyUI-caption-clean）")

    print("\n7. 提示词个性化覆盖 load_prompts")
    # load_prompts 读 PROMPTS_FILE，缺键回退默认、空串回退默认、损坏文件回退默认。
    prompts_backup = rec.PROMPTS_FILE
    rec.PROMPTS_FILE = os.path.join(tmp, "prompts_override.json")
    try:
        # 无文件 → 全默认
        p = rec.load_prompts()
        check("无覆盖文件时全默认",
              p["system"] == rec.SYSTEM_PROMPT
              and p["character"] == rec.CHARACTER_PROMPT
              and p["style"] == rec.STYLE_PROMPT)

        # 写部分覆盖（只改 system，style 设空串应回退默认）
        with open(rec.PROMPTS_FILE, "w", encoding="utf-8") as f:
            json.dump({"system": "Custom system.", "style": ""}, f)
        p = rec.load_prompts()
        check("覆盖 system 生效", p["system"] == "Custom system.")
        check("空串 style 回退默认", p["style"] == rec.STYLE_PROMPT)
        check("未覆盖 character 回退默认", p["character"] == rec.CHARACTER_PROMPT)

        # 损坏文件 → 全默认，不抛异常
        with open(rec.PROMPTS_FILE, "w", encoding="utf-8") as f:
            f.write("{ not json")
        p = rec.load_prompts()
        check("损坏文件回退默认", p["style"] == rec.STYLE_PROMPT)
    finally:
        rec.PROMPTS_FILE = prompts_backup

    print("\n8. API 后端（--backend api）")

    # recaption.py 是 `python -I` 子进程，靠把自身目录加进 sys.path 来 import
    # openai_client。这里模拟同一路径；真实请求是真实计费，chat() 整段换掉。
    here_dir = os.path.dirname(os.path.abspath(rec.__file__))
    if here_dir not in sys.path:
        sys.path.insert(0, here_dir)
    import openai_client as oa

    big = os.path.join(tmp, "big_api.png")
    small = os.path.join(tmp, "small_api.png")
    Image.new("RGB", (3000, 2000), (120, 80, 60)).save(big)
    Image.new("RGB", (640, 480), (10, 200, 30)).save(small)

    chat_backup = oa.chat
    calls = []

    def fake_chat(messages, *, base_url, api_key, model, timeout=300):
        calls.append({"messages": messages, "base_url": base_url,
                      "model": model, "timeout": timeout,
                      "has_key": api_key == "sk-rec-test"})
        return "The image features a cat girl standing in a corridor.\n\nShe smiles."

    env_backup = {k: os.environ.get(k) for k in
                  (oa.ENV_API_KEY, oa.ENV_API_BASE_URL, oa.ENV_API_MODEL,
                   oa.ENV_API_TIMEOUT)}
    try:
        oa.chat = fake_chat
        os.environ[oa.ENV_API_KEY] = "sk-rec-test"
        os.environ[oa.ENV_API_BASE_URL] = "https://gw.example/v1/"
        os.environ[oa.ENV_API_MODEL] = "vision-model"
        os.environ[oa.ENV_API_TIMEOUT] = "77"

        # ① 大图按长边上限缩放，与本地后端同一套
        calls.clear()
        out = os.path.join(tmp, "api_out.txt")
        rec.run_recaption(big, "style", out, backend="api")
        check("API 重写调了一次", len(calls) == 1, str(len(calls)))
        m = calls[0]["messages"]
        check("消息是 system + user", [x["role"] for x in m] == ["system", "user"])
        check("system 用的是有效提示词", m[0]["content"] == rec.load_prompts()["system"])
        check("模式提示词原样送入",
              m[1]["content"][0] == {"type": "text", "text": rec.STYLE_PROMPT})
        check("连接参数来自环境变量", calls[0]["model"] == "vision-model" and
              calls[0]["has_key"] and calls[0]["timeout"] == 77.0, str(calls[0]["model"]))
        url = m[1]["content"][1]["image_url"]["url"]
        check("图片是 jpeg data URL", url.startswith("data:image/jpeg;base64,"))
        import base64
        with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as im:
            check("大图长边压到 1536", max(im.size) == 1536, str(im.size))
            check("宽高比保持", im.size == (1536, 1024), str(im.size))

        # ② 小图不放大
        calls.clear()
        rec.run_recaption(small, "character", out, backend="api")
        url = calls[0]["messages"][1]["content"][1]["image_url"]["url"]
        with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as im:
            check("小图保持原尺寸", im.size == (640, 480), str(im.size))
        check("人物模式提示词送入",
              calls[0]["messages"][1]["content"][0]["text"] == rec.CHARACTER_PROMPT)

        # ③ 输出过清洗链：开场套话与角色名都要被处理
        with open(out, encoding="utf-8") as f:
            text = f.read()
        check("结果非空", bool(text.strip()), repr(text))
        check("开场套话被去掉", not text.startswith("The image features"), repr(text[:60]))
        check("角色名被改写", "cat girl" not in text.lower(), repr(text))

        # ④ 缺配置：非零退出、不发请求
        calls.clear()
        saved_model = os.environ.pop(oa.ENV_API_MODEL)
        try:
            try:
                rec.run_recaption(small, "style", out, backend="api")
                check("缺模型名时退出非零", False, "没退出")
            except SystemExit as e:
                check("缺模型名时退出非零", e.code == 1, str(e.code))
            check("缺配置时不发请求", calls == [], str(len(calls)))
        finally:
            os.environ[oa.ENV_API_MODEL] = saved_model

        # ⑤ 服务端报错：非零退出
        def boom(*a, **kw):
            raise oa.OpenAIError("API 返回 HTTP 401：鉴权失败，请检查 API Key")
        oa.chat = boom
        try:
            rec.run_recaption(small, "style", out, backend="api")
            check("API 报错时退出非零", False, "没退出")
        except SystemExit as e:
            check("API 报错时退出非零", e.code == 1, str(e.code))

        # ⑥ dry-run 在 API 后端下照样不碰网络
        oa.chat = fake_chat
        calls.clear()
        dry = os.path.join(tmp, "api_dry.txt")
        rec.run_recaption(small, "style", dry, dry_run=True, backend="api")
        with open(dry, encoding="utf-8") as f:
            check("dry-run 写入固定文本", f.read() == rec.DRY_RUN_TEXT)
        check("dry-run 不发请求", calls == [], str(len(calls)))
    finally:
        oa.chat = chat_backup
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
