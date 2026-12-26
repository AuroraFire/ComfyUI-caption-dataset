"""Standalone subprocess entry point: re-caption one image with ToriiGate or an API.

Invoked by routes.py as a one-shot child process:

    <venv python> -I recaption.py --image <abs> --mode <mode> --out <outfile>

The child loads the gguf + mmproj, runs a single ``create_chat_completion``,
writes the prose to ``--out`` and exits — the process exit returns all VRAM.

The prose is written ONLY to the ``--out`` file. stdout/stderr are logs: in
particular ``import llama_cpp`` prints 4 banner lines to stdout, so callers
must never read stdout as the result.
"""

import base64
import io
import json
import os
import re
import sys

from PIL import Image, ImageOps

SYSTEM_PROMPT = ("You are image captioning expert. "
                 "Describe user's picture according to requested format and instructions.")

CHARACTER_PROMPT = """Write a detailed prose description of this image as continuous paragraphs.

Begin directly with the scene or the subject. Never open with "The image", "This image", "The picture", "In this image" or any similar framing phrase.

Cover, in this order: framing and camera angle, then the subject's appearance (fur or skin color, hair, eyes, ears, tail, build), then pose and limb placement, then clothing and what is exposed, then hands, then nearby objects, then background.

Hard rules:
- English, plain declarative sentences. Third person. Use 3 to 5 paragraphs.
- Only what occupies pixels in this frame: positions, counts, colors, shapes, materials, clothing state, body parts, limb placement, objects, background.
- Never name a character, person, franchise, series, artist or species (no "Lucario", "Pokemon", "cat girl", "cow girl" and the like - describe the features instead).
- Never mention art style, medium, rendering, quality, signature or watermark.
- Never evaluate or interpret. No atmosphere, mood, feeling, emotion, tension, beauty, elegance, energy, narrative, or what the image "invites", "suggests", "conveys", "evokes", "creates a sense of" or "adds a pop of color" to.
- Do not read the subject's mental state off the face. Report the face factually: eyes open or closed, mouth open or closed, tongue visible or not, blush present or not.
- No commentary on what the image is for, who it appeals to, or how it was made."""

STYLE_PROMPT = """Write a detailed prose description of this image as continuous paragraphs.

Begin directly with the scene or the subject. Never open with "The image", "This image", "The picture", "In this image" or any similar framing phrase.

Cover, in this order: framing and camera angle, then the subject's species and appearance (fur or skin color, hair, body build, ears, tail, horns, wings), then pose and limb placement, then clothing and what is exposed, then hands, then nearby objects, then background and lighting direction.

Hard rules:
- English, plain declarative sentences. Third person. Use 3 to 5 paragraphs.
- Only what occupies pixels in this frame: positions, counts, colors, shapes, materials, clothing state, body parts, limb placement, objects, background, light direction.
- Always name the species or creature type in plain words ("a goat woman", "a lizard man", "an anthro fox", "a human woman"). This is content, not identity, and it is required.
- Never name a specific character, franchise, series, artist, or work (no "Lucario", "Pokemon", "SomeArtist").
- Never mention art style, medium, rendering, quality, signature, watermark, or the artist.
- Never evaluate or interpret. No atmosphere, mood, feeling, emotion, tension, beauty, elegance, energy, narrative, or what the image "invites", "suggests", "conveys", "evokes", "creates a sense of" or "adds a pop of color" to.
- Do not read the subject's mental state off the face. Report the face factually: eyes open or closed, mouth open or closed, tongue visible or not, blush present or not.
- No commentary on what the image is for, who it appeals to, or how it was made."""

MODE_PROMPTS = {
    "character": CHARACTER_PROMPT,
    "style": STYLE_PROMPT,
}

# 个性化提示词覆盖文件。默认值留在代码里（继续和 workflow 对齐、被测试锁定），
# 这个 gitignored 文件只存「覆盖」：缺键回退默认、空串或删键 = 用默认、
# 删文件 = 全部恢复默认。子进程每次点击都重新读它，所以改完无需重启。
# 放在 runtime/ 下，和 routes.py 的 RECAPTION_PROMPTS_FILE 同一个位置。
PROMPTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "runtime", "recaption_prompts.json")


def load_prompts() -> dict:
    """Return the effective prompts: defaults overlaid with any file overrides.

    Keys are "system" / "character" / "style". A present-but-empty value falls
    back to the default too, so "恢复默认" = delete the key (or the file).
    """
    effective = {"system": SYSTEM_PROMPT,
                 "character": CHARACTER_PROMPT,
                 "style": STYLE_PROMPT}
    if not os.path.isfile(PROMPTS_FILE):
        return effective
    try:
        with open(PROMPTS_FILE, encoding="utf-8") as f:
            overrides = json.load(f)
    except (OSError, json.JSONDecodeError):
        # 覆盖文件损坏时不挡推理：退回默认，比让整个重写失败强。
        return effective
    if not isinstance(overrides, dict):
        return effective
    for key in ("system", "character", "style"):
        val = overrides.get(key)
        if isinstance(val, str) and val.strip():
            effective[key] = val
    return effective

DRY_RUN_TEXT = "A goat woman stands in a stone corridor.\n\nShe wears a dark cloak."


# --------------------------------------------------------------------------- #
# Caption cleaning chain — ported verbatim from ComfyUI-caption-clean/nodes.py #
#                                                                             #
# ToriiGate opens captions with "The image features ...", closes with "the    #
# overall atmosphere is ...", and abandons the naming ban under pressure, so  #
# prompt wording alone does NOT remove it. The workflow's real enforcement is #
# this post-processing chain (推理 → CaptionClean → 保存). recaption.py runs  #
# standalone under `python -I`, so it cannot import the sibling package; the  #
# chain is copied here and locked by a consistency test in test_recaption.py. #
# --------------------------------------------------------------------------- #

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.S | re.I)
ARTIFACTS = re.compile(
    r"<\|im_(?:start|end)\|>|<\|endoftext\|>|<\|vision_(?:start|end)\|>|"
    r"<\|image_pad\|>|<\|video_pad\|>|</?think>|<\|(?:start|end)oftext\|>",
    re.I,
)
MARKDOWN_LEAD = re.compile(r"^\s{0,3}(?:#{1,6}\s*|[-*+]\s+|\d+\.\s+)", re.M)

# Species / franchise names that must not appear: LoRA would bind them to the trigger.
LEAK_REWRITES = {
    "lucario": "a bipedal canine figure with blue and black fur, a cream muzzle and chest spike",
    "pokemon": "a stylized creature",
    "pokémon": "a stylized creature",
    "pikachu": "a small round yellow creature",
    "eevee": "a small brown quadruped",
    "zoroark": "a bipedal canine figure with dark fur",
    "gardevoir": "a slender white-and-green humanoid figure",
    "cat girl": "a feline-eared figure",
    "cow girl": "a figure with bovine ears and horns",
    "fox girl": "a fox-eared figure",
    "dog girl": "a dog-eared figure",
    "wolf girl": "a wolf-eared figure",
    "rabbit girl": "a long-eared figure",
    "kemono": "an animal-featured figure",
    "furry character": "an animal-featured figure",
    "anthropomorphic character": "an animal-featured figure",
}

# Fur colours, used to detect a replacement contradicting the model's own observation.
COLOR_WORD = (
    r"blue|black|white|red|orange|yellow|green|purple|pink|brown|grey|gray|"
    r"cream|golden|gold|silver|tan|auburn|pale|dark|light"
)
FUR_PHRASE = re.compile(
    rf"\b((?:{COLOR_WORD})(?:\s+(?:and|,)\s+(?:{COLOR_WORD}))*)\s+fur\b", re.I
)


def _color_set(phrase: str) -> frozenset:
    return frozenset(m.group(0).lower() for m in re.finditer(COLOR_WORD, phrase, re.I))


# Sentences that evaluate rather than describe. LoRA learns these as content, so drop them.
INTERPRETIVE = re.compile(
    r"\b(?:atmosphere|mood|ambience|feeling|emotion|tension|narrative|story|"
    r"elegance|elegant|beauty|beautiful|stunning|vibrant|serene|"
    r"invites?|inviting|suggests?|suggesting|conveys?|conveying|evokes?|evoking|"
    r"adds?|adding|provides?|providing|creates?|creating|gives?|giving|"
    r"contributes?|contributing|enhances?|enhancing|emphasi[sz]es?|emphasi[sz]ing|"
    r"draws the eye|focal point|visual interest|"
    r"sense of|touch of|pop of|feel|"
    r"viewer|artwork|composition|rendering|aesthetic|style|stylized|"
    r"masterpiece|high quality|highly detailed|intricate detail|"
    r"distress|discomfort|pain|pleasure|arousal|enjoyment|"
    r"playful|smug|seductive|provocative|alluring|mischievous|cheerful|suggestive|"
    r"expression (?:is|of) one of|indicating|implying|as if|"
    r"post-coital|explicit nature|the (?:image|scene) is|the overall|focusing on|"
    r"highly explicit|graphic sexual scene|sexual scene|drawing all focus)\b",
    re.I,
)

# Participial tails that editorialise: ", casting a warm glow on the scene".
PARTICIPIAL_TAIL = re.compile(
    r",\s*(?:casting|creating|drawing|adding|giving|suggesting|conveying|evoking|"
    r"providing|contributing|enhancing|emphasi[sz]ing|focusing on|highlighting|"
    r"underscoring|emphasizing)[^.!?]*",
    re.I,
)

# Interpretive prepositional phrases that can be excised without losing the sentence.
PHRASE_NOISE = re.compile(
    r"\s*\b(?:in|with)\s+an?\s+(?:highly\s+)?(?:explicit|sexual|erotic|provocative|"
    r"suggestive|post-coital|sensual|intimate)\s+"
    r"(?:pose|manner|way|scene|context|setting|state|posture)\b",
    re.I,
)

# Framing phrases that carry no visual information; LoRA gains nothing from them.
FRAMING = re.compile(
    r"^(?:The (?:image|picture|photo|photograph|artwork|illustration|scene)\s+"
    r"(?:features|depicts|shows|displays|presents|captures|portrays)\s+)",
    re.I,
)

# Scene-level openers: "An explicit sexual scene between two characters." says nothing
# the subject list does not, so keep only the subject list.
SCENE_OPENER = re.compile(
    r"^(?:an?\s+)?(?:highly\s+|extremely\s+|very\s+)*(?:explicit\s+|graphic\s+|erotic\s+)*"
    r"sexual\s+scene\s+between\s+([^.;]+[.;]?)",
    re.I,
)
SCENE_OPENER_BARE = re.compile(
    r"^(?:an?\s+)?(?:highly\s+|extremely\s+|very\s+)*(?:explicit\s+|graphic\s+|erotic\s+)*"
    r"sexual\s+scene[.;]?\s*",
    re.I,
)

# "Her pose is suggestive" -- the pose of an explicit image is sexual, so say that instead
# of the coyness. "Her expression is playful, with her tongue sticking out" -- keep the
# physical fact, drop the mood label.
POSE_PREDICATE = re.compile(
    r"\b(Her|His|Its|Their)\s+pose\s+is\s+"
    r"(?:suggestive|seductive|inviting|provocative|erotic|sensual|alluring|coquettish)\b",
    re.I,
)
EXPRESSION_TONGUE = re.compile(
    r"\b(Her|His|Its|Their)\s+(?:expression|face)\s+(?:is|looks|seems|appears)\s+"
    r"[^,;.]+?,\s*with\s+\1\s+tongue\s+sticking\s+out(?:\s+slightly)?",
    re.I,
)


def rewrite_subjective_predicates(text: str) -> str:
    """Swap mood labels for the factual statement they were stands-in for."""
    text = POSE_PREDICATE.sub(r"\1 pose is sexual", text)
    text = EXPRESSION_TONGUE.sub(lambda m: f"{m.group(1)} tongue sticks out", text)
    return text


def clean_caption(raw: str, keep_paragraphs: bool = False) -> str:
    """Strip reasoning blocks, chat artifacts, headings.

    Collapses to one line by default (the LoRA .txt convention). With `keep_paragraphs`
    the blank-line grouping survives as "\\n\\n", which is what prose captions read as
    in the dataset viewer.
    """
    text = THINK_BLOCK.sub(" ", raw)
    text = ARTIFACTS.sub(" ", text)
    text = re.sub(r"^\s*<think>.*", " ", text, flags=re.S | re.I)
    text = MARKDOWN_LEAD.sub(" ", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]{2,}", " ", text)
    if keep_paragraphs:
        paragraphs = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
        text = "\n\n".join(p for p in paragraphs if p)
    else:
        text = re.sub(r"\n{2,}", " ", text)
        text = re.sub(r"\s*\n\s*", " ", text)
    return text.strip()


def rewrite_leaks(text: str) -> str:
    """Replace stubborn species/franchise names with appearance descriptions."""
    text = re.sub(
        r"\s*\b(?:from|of)\s+the\s+(?:pok[eé]mon|nintendo|game freak)\b"
        r"(?:\s+(?:franchise|series|universe|games?))?",
        "",
        text,
        flags=re.I,
    )

    pattern = re.compile(
        r"\b(?:the\s+)?("
        + "|".join(re.escape(n) for n in sorted(LEAK_REWRITES, key=len, reverse=True))
        + r")(?:\s+(?:franchise|series|character|game))?(?:[- ]style)?\b",
        re.I,
    )

    def _sub(m: re.Match) -> str:
        replacement = LEAK_REWRITES[m.group(1).lower()]
        own = FUR_PHRASE.search(replacement)
        if own:
            start = text.rfind(".", 0, m.start())
            start = 0 if start == -1 else start + 1
            end = text.find(".", m.end())
            end = len(text) if end == -1 else end
            stated = [_color_set(x.group(1)) for x in FUR_PHRASE.finditer(text[start:end])]
            if any(s != _color_set(own.group(1)) for s in stated):
                replacement = re.sub(
                    rf"{re.escape(own.group(1))}\s+fur,?\s*", "", replacement, flags=re.I
                )
                replacement = re.sub(r"\s+with\s*$", "", replacement.strip())
                replacement = re.sub(r"\s{2,}", " ", replacement).strip(" ,")
        return replacement

    text = pattern.sub(_sub, text)
    text = re.sub(r"\b(a|an|the)\s+(a|an)\s+", r"\1 ", text, flags=re.I)
    text = re.sub(r"\bfrom the a\b", "with a", text, flags=re.I)
    text = re.sub(r"\s*,\s*,", ", ", text)
    text = re.sub(r"\s{2,}", " ", text)
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text.strip()


def _repair_broken_clause(s: str) -> str:
    """Patch the grammar gaps that excising an interpretive word leaves behind."""
    s = re.sub(r"\b(?:intense|great|sheer|obvious|visible)\s+or\s+", "", s, flags=re.I)
    s = re.sub(
        r",\s*(?:or\s+)?(?:ecstasy|pleasure|bliss|arousal|satisfaction|enjoyment)\b"
        r"(?=\s*[.!?]|\s*$)",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"\bof\s+(?:and|or)\s+", "of ", s, flags=re.I)
    s = re.sub(
        r",?\s*\b(?:recent|signs? of|evidence of)\s+(?:ejaculation|intercourse|activity)"
        r"[^.!?]*",
        "",
        s,
        flags=re.I,
    )
    # INTERPRETIVE 单个词删掉后，若它是「a state of / an expression of / full of」
    # 这类结构的**唯一宾语**，剩下的介词结构就是悬空的：
    #   "...on their faces, a state of pleasure." → "...on their faces, a state of."
    # 光删宾语不管结构，读者看到的是 "a state of." —— 比整句丢掉更糟。
    # 所以这里连整个结构一起删。
    s = re.sub(
        r",?\s*\b(?:in|with|at|from)?\s*(?:a|an)\s+"
        r"(?:state|expression|look|sense|air|touch|mix|combination)\s+of\s*(?=[.!?,;]|$)",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(
        r",?\s*\b(?:full|filled|signs?|evidence|show(?:ing)?)\s+(?:of\s+)?"
        r"(?=[.!?,;]|$)",
        "",
        s,
        flags=re.I,
    )
    # 兜底：任何介词/冠词直接顶到标点前，都是被删掉了宾语
    s = re.sub(r"\b(?:of|with|in|at|from|for|by|a|an|the)\s+(?=[.,;!?])", "", s, flags=re.I)
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"\s+([.,;])", r"\1", s)
    s = re.sub(r",\s*,", ",", s)
    s = re.sub(r",\s*(?=[.!?])", "", s)        # 句尾悬空逗号
    return s.strip(" ,;")


def scrub_phrases(text: str) -> str:
    """Remove editorialising clauses at phrase level, so the sentence survives."""
    out = PARTICIPIAL_TAIL.sub("", text)
    out = PHRASE_NOISE.sub("", out)
    out = re.sub(r",\s+revealing\b", ", showing", out, flags=re.I)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([.,;])", r"\1", out)
    return out.strip()


def _norm_sentence(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _is_duplicate(a: str, b: str, threshold: float = 0.7) -> bool:
    wa, wb = set(_norm_sentence(a).split()), set(_norm_sentence(b).split())
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= threshold


def _is_fragment(s: str) -> bool:
    """True when a sentence no longer has a plausible subject after surgery."""
    low = s.strip().lower()
    if re.match(r"^(?:a|an|the)?\s*(?:and|or|but|with|of|between|from|in|on)\b", low):
        return True
    # 只剩「主语 + 系动词」的空壳："They are." / "Their faces show." / "It is."
    # 删掉宾语后句子结构还在，但**没有任何内容**了。这种也不能留。
    if re.match(
        r"^\s*(?:the\s+|a\s+|an\s+|his\s+|her\s+|its\s+|their\s+|this\s+|that\s+)?"
        r"[\w' -]{0,30}?\b(?:is|are|was|were|has|have|show|shows|showing|"
        r"lies|sits|stands|wears|holds)\s*[.!?]?\s*$",
        low,
    ):
        return True
    return not re.search(r"\b(?:is|are|was|were|has|have|lies|sits|stands|wears|holds)\b", low)


def _starts_with_bare_verb(s: str) -> bool:
    """True when the sentence still opens on a bare verb (no subject at all).

    只认小写开头——大写 "Is that a cat?" 是疑问句，不是缺主语。
    """
    return bool(re.match(r"^\s*(is|are|was|were|has|have)\b", s))


# --------------------------------------------------------------------------- #
# 句子完整性校验
#
# 清洗链靠「删词」达到目的（删评价词、删框架句），而删词必然会制造语法残骸。
# 前面几处 _repair_broken_clause / prepend_missing_subject 是**定点补丁**，
# 只能修已经想到的形态；这个 _looks_broken 是**兜底闸门**：洗完还残的句子
# 整句丢掉，而不是交给用户。
#
# 判据设计原则：**只捉无争议的错**。宁可漏捉（留一句略有瑕疵的），
# 也不要误捉（把好句子整句删掉，白白丢信息）。
#
# 2026-11-27 在 177 张真实字幕上量化过：修复前 520 句里 19 句真残（3.7%），
# 另有 2 句误报（纯 tag 行里的 "?, " 被当成逗号句号）——误报的教训是
# **必须先排除 tag 行**，tag 行本来就是一整行逗号分隔，不存在句法。
# --------------------------------------------------------------------------- #

# 句末悬空的连接词/介词："...eyes are closed in." / "...a state of."
# 两种必须区分的情况：
#   "her eyes are closed in."     ← 悬空，要捉
#   "caught mid-walk-in."         ← 连字符词的一部分，不是悬空
# 所以用 (?<![\w-]) 要求前面不是词字符也不是连字符。
# "around"/"through"/"inside" 不在名单里——它们可以合法收尾（"she turns around."），
# v1 审计的误报就是这么来的。
_ORPHAN_TAIL = re.compile(
    r"(?<![\w-])(?:and|or|of|with|for|between|in|at|on)\s*[.!?]\s*$",
    re.I,
)

# 同类但出现在句中："...eyes are closed in, and her mouth is open."
# 悬空介词后面没有宾语，直接接 ", and" 继续下一个分句。
# 同样要排除连字符词（"mid-walk-in, and ..." 里 in 是 walk-in 的一部分）。
_ORPHAN_TAIL_MID = re.compile(
    r"(?<![\w-])(?:and|or|of|with|for|between|in|at|on)\s*,\s*"
    r"(?:and|or|but|while|with)\b",
    re.I,
)

# 逗号/分号直接顶到句号："...deep blush,." / "...from the vagina,."
_COMMA_STOP = re.compile(r"[,;]\s*[.!?]\s*$")

# 「of/and 后直接接逗号再续」："...one of intense passion and, captured in..."
_ORPHAN_CONJ_COMMA = re.compile(r"\b(?:of|and|or|with)\s*,\s+\S")

# 空壳：主语 + 系动词但没有表语。"They are." / "Their faces show."
_EMPTY_SHELL = re.compile(
    r"^(?:the\s+|a\s+|an\s+|his\s+|her\s+|its\s+|their\s+|this\s+|that\s+)?"
    r"[\w'-]{0,20}(?:\s+[\w'-]{1,15}){0,2}\s+"
    r"(?:is|are|was|were|has|have|shows?|showing|lies|sits|stands|wears|holds)"
    r"\s*[.!?]?\s*$",
    re.I,
)

# 及物动词后面直接接连词/逗号，说明宾语被删掉了：
#   "Their faces show, and their bodies are tense."   ← show 少了宾语
#   "Their faces show droplets of sweat, and ..."     ← 正常，不命中
_VERB_MISSING_OBJECT = re.compile(
    r"\b(?:shows?|showing|exhibits?|reveals?|displays?|features?|depicts?)\s*,\s*"
    r"(?:and|or|but|while|with)\b",
    re.I,
)

# 冠词/介词残骸：INTERPRETIVE 删词后常在同一位置留下孤零零的冠词。
# 三种实测形态（都来自真实推理输出）：
#   "She has a, expression, with her tongue out."        ← 冠词后直接逗号
#   "...a wooden texture an indoor setting."             ← 两个名词间缺介词（was in）
#   "...body language a and connection."                 ← 冠词接 and
# 注意不许误伤正常用法（"A cat sits on a mat." / "a warm feeling"）。
_ARTICLE_COMMA = re.compile(r"\b(?:a|an|the)\s*,\s*[a-z]", re.I)
_NOUN_ARTICLE = re.compile(
    r"\b(?:texture|surface|wall|floor|room|setting|background|light|scene|frame)"
    r"\s+(?:an?|the)\s+\w",
    re.I,
)
_ARTICLE_AND = re.compile(r"\ba\s+and\s+\w", re.I)


def _looks_like_tag_line(s: str) -> bool:
    """整行是 Danbooru tag 堆砌（逗号分隔的短块），不是散文。

    判据和前端 core.js:looksLikeTags 一致：逗号块 ≥5 个且短块（≤4 词）占 80% 以上。
    tag 行没有句法，任何「残缺」检查对它都没意义 —— v1 审计里
    "dagasi, 1girl, ..., ?, parted lips, @ @" 就是被 "?, " 误判成逗号句号的。
    """
    blocks = [b.strip() for b in s.split(",") if b.strip()]
    if len(blocks) < 5:
        return False
    short = sum(1 for b in blocks if len(b.split()) <= 4)
    return short / len(blocks) >= 0.8


def _looks_broken(s: str) -> bool:
    """这句话洗完之后还残留语法残骸吗？True = 该整句丢弃。

    只判无争议的四种形态，且 tag 行一律放行。
    """
    t = s.strip()
    if not t:
        return True
    if _looks_like_tag_line(t):
        return False                      # tag 行没有句法，不适用
    if re.match(r"^(?:is|are|was|were)\b", t):
        return True                       # 裸系动词开头
    if _ORPHAN_TAIL.search(t):
        return True                       # 句末悬空连接词/介词
    if _ORPHAN_TAIL_MID.search(t):
        return True                       # 句中悬空介词后接 ", and"
    if _COMMA_STOP.search(t):
        return True                       # 逗号直接接句号
    if _ORPHAN_CONJ_COMMA.search(t):
        return True                       # of/and 后接逗号再续
    if _VERB_MISSING_OBJECT.search(t):
        return True                       # 及物动词后直接逗号，宾语丢了
    if _ARTICLE_COMMA.search(t):
        return True                       # 冠词后直接逗号
    if _NOUN_ARTICLE.search(t):
        return True                       # 名词后直接接冠词，介词丢了
    if _ARTICLE_AND.search(t):
        return True                       # 冠词接 and
    if _EMPTY_SHELL.match(t):
        return True                       # 有主语有系动词但没表语
    return False


def prepend_missing_subject(s: str) -> str:
    """Fix a sentence that opens on a bare be-verb with no subject.

    ToriiGate sometimes splits a sentence on the period and resumes the next one
    without a subject ("...floor. is one of satisfaction..."). That "is" has real
    content (the subject's state), so dropping it loses information; instead the
    subject is implied from the previous sentence, so prepend "It".

    Only lowercase "is/are/was/were" is treated — a capitalised "Is that a cat?"
    is a question and must be left alone.
    """
    if re.match(r"^(is|are|was|were)\b", s):
        return "It " + s[0].lower() + s[1:]
    return s


def trim_interpretation(text: str, keep_paragraphs: bool = False) -> str:
    """Drop evaluative/commentary sentences and near-duplicates, keep factual ones."""
    parts = [
        s.strip()
        for s in re.split(r"\n\s*\n" if keep_paragraphs else r"(?<=[.!?])\s+", text)
        if s.strip()
    ]
    kept: list[str] = []
    for idx, block in enumerate(parts):
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", block) if s.strip()]
        survivors: list[str] = []
        for sidx, s in enumerate(sentences):
            s = prepend_missing_subject(scrub_phrases(s))
            if not s:
                continue
            if INTERPRETIVE.search(s):
                salvaged = scrub_phrases(INTERPRETIVE.sub("", s)).strip(" ,;")
                salvaged = _repair_broken_clause(salvaged)
                # INTERPRETIVE 里「The overall」和「atmosphere」是两条独立 pattern，
                # 一次 sub 会把主语连限定词一起吃光，剩下裸系动词
                # （"The overall atmosphere is one of ..." → "is one of ..."）。
                # prepend_missing_subject 在上面就跑过了，那时主语还在，补不上
                # 删除**之后**才出现的缺失，所以这里必须再补一次。
                salvaged = prepend_missing_subject(salvaged)
                is_subject_line = idx == 0 and sidx == 0 and not kept and not survivors
                # 兜底闸门：补主语、修残句都做过之后仍然残缺的，整句丢弃。
                # 这是最后一关，拦的是「前面所有定点补丁都没预见到」的新形态。
                # 宁可少一句描述，也不要把 "a state of." 这种残骸写进训练数据。
                if _looks_broken(salvaged):
                    if is_subject_line and not _looks_broken(s):
                        survivors.append(s)
                    continue
                if len(salvaged.split()) >= 6 and not _is_fragment(salvaged):
                    survivors.append(salvaged)
                elif is_subject_line:
                    survivors.append(s)
                continue
            # 没命中评价词、但那句话本身就已经残了（模型原始输出就缺胳膊少腿）
            if _looks_broken(s):
                continue
            if any(_is_duplicate(s, k) for k in kept):
                continue
            survivors.append(s)
        if survivors:
            kept.append(" ".join(survivors))
    joiner = "\n\n" if keep_paragraphs else " "
    out = joiner.join(kept).strip()
    return out if len(out.split()) >= 25 else text


def strip_framing(text: str) -> str:
    """Rewrite the opening so it starts on the subject, not 'The image features ...'."""
    out = FRAMING.sub("", text.strip())
    m = SCENE_OPENER.match(out)
    if m:
        out = f"{m.group(1).strip()} {out[m.end():].strip()}".strip()
    else:
        m = SCENE_OPENER_BARE.match(out)
        if m and len(out[m.end():].strip()) >= 40:
            out = out[m.end():]
    if out and out[0].islower():
        out = out[0].upper() + out[1:]
    return out


def _warn_conflicts(text: str) -> None:
    """Log sentences that name two different fur colours -- one of them is wrong."""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        sets = {_color_set(x.group(1)) for x in FUR_PHRASE.finditer(sentence)}
        if len(sets) > 1:
            print(f"[caption-clean] possible colour conflict: {sentence[:140]}")


def process(raw: str, keep_paragraphs: bool = False) -> str:
    """Full cleaning chain, in the order that keeps a leaked name from costing a sentence."""
    caption = rewrite_subjective_predicates(raw)
    caption = rewrite_leaks(caption)
    caption = strip_framing(caption)
    caption = trim_interpretation(caption, keep_paragraphs)
    _warn_conflicts(caption)
    caption = clean_caption(caption, keep_paragraphs)
    return caption


def build_messages(prompt: str, image_path: str) -> list:
    """Build a llama-cpp chat message list: system + one multimodal user message."""
    b64 = base64.b64encode(load_and_resize(image_path)).decode("ascii")
    return [
        {"role": "system", "content": load_prompts()["system"]},
        {"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url",
             "image_url": {"url": "data:image/jpeg;base64," + b64}},
        ]},
    ]


def load_and_resize(image_path: str, max_side: int = 1536) -> bytes:
    """Read an image, EXIF-transpose, convert to RGB, downscale long side, return JPEG bytes.

    Mirrors nodes.py:_load_image minus torch/numpy: the image is kept as PIL and
    encoded whole, since the instruct node's single-image path does not re-scale.
    """
    with Image.open(image_path) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        w, h = im.size
        if max_side > 0 and max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                           Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=95)
        return buf.getvalue()


def _models_dir() -> str:
    """ComfyUI root's models/LLM dir, walking up from this repo file."""
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "models", "LLM",
    )


# 约定文件名。检查（envcheck.py）与推理共用这两个名字，改这里就两边一起变——
# 两处各写一份会表现为「环境检查说有文件、跑起来说找不到」。
TORIIGATE_MODEL_NAME = "ToriiGate-0.5_Q5_K_L.gguf"
TORIIGATE_MMPROJ_NAME = "mmproj_BF16.gguf"


ENV_MODEL = "CAPTION_RECAPTION_MODEL"
ENV_MMPROJ = "CAPTION_RECAPTION_MMPROJ"
ENV_CHAT_HANDLER = "CAPTION_RECAPTION_CHAT_HANDLER"

VALID_CHAT_HANDLERS = ("qwen35", "mtmd")


def model_paths(cfg: dict | None = None) -> tuple[str, str]:
    """本地重新描述要用的两个 gguf 路径：(模型权重, mmproj)。

    优先级：环境变量（子进程 `CAPTION_RECAPTION_*` 或外部 `RECAPTION_*`）
    > cfg 中的 `recaption_model_path` / `recaption_mmproj_path` > models/LLM 默认名。
    """
    cfg = cfg or {}
    models_dir = _models_dir()
    model_path = (os.environ.get(ENV_MODEL)
                  or os.environ.get("RECAPTION_MODEL")
                  or str(cfg.get("recaption_model_path") or "").strip()
                  or os.path.join(models_dir, TORIIGATE_MODEL_NAME))
    mmproj = (os.environ.get(ENV_MMPROJ)
              or os.environ.get("RECAPTION_MMPROJ")
              or str(cfg.get("recaption_mmproj_path") or "").strip()
              or os.path.join(models_dir, TORIIGATE_MMPROJ_NAME))
    return model_path, mmproj


def child_env(cfg: dict, model_path: str, mmproj: str) -> dict:
    """本地重描述子进程环境变量（只传模型路径与 handler，不传凭据）。"""
    env = os.environ.copy()
    env[ENV_MODEL] = model_path
    env[ENV_MMPROJ] = mmproj
    handler = str(cfg.get("recaption_chat_handler") or "qwen35").strip().lower()
    env[ENV_CHAT_HANDLER] = handler if handler in VALID_CHAT_HANDLERS else "qwen35"
    return env


def _caption_local(prompt: str, image_path: str) -> str:
    """本地 ToriiGate：惰性加载 llama_cpp（import 时打 4 行横幅），跑一次补全。"""
    # Imported lazily: llama_cpp prints 4 banner lines to stdout on import, and the
    # module must stay importable by tests without that noise or the heavy load.
    from llama_cpp import Llama
    from llama_cpp import llama_chat_format as fmt

    model_path, mmproj = model_paths()
    handler_kind = (os.environ.get(ENV_CHAT_HANDLER) or "qwen35").strip().lower()

    try:
        if handler_kind == "mtmd":
            cls = getattr(fmt, "MTMDChatHandler", None)
            if cls is None:
                print("recaption failed: 当前 llama-cpp-python 不支持 MTMDChatHandler，"
                      "请升级 llama-cpp-python，或切回 qwen35 handler",
                      file=sys.stderr)
                sys.exit(1)
            handler = cls(clip_model_path=mmproj, verbose=False)
        else:
            cls = getattr(fmt, "Qwen35ChatHandler", None)
            if cls is None:
                print("recaption failed: 当前 llama-cpp-python 缺少 Qwen35ChatHandler，"
                      "请升级 llama-cpp-python", file=sys.stderr)
                sys.exit(1)
            handler = cls(clip_model_path=mmproj, verbose=False,
                          enable_thinking=False)
        llm = Llama(model_path=model_path, chat_handler=handler,
                    n_gpu_layers=-1, n_ctx=4096, verbose=False)
        result = llm.create_chat_completion(
            messages=build_messages(prompt, image_path),
            seed=1234,
            max_tokens=1536,
        )
        return result["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"recaption failed: {e}", file=sys.stderr)
        sys.exit(1)


def _caption_api(prompt: str, image_path: str) -> str:
    """OpenAI 兼容接口：同一套 system / 提示词、同一套图片缩放，只换消息格式。"""
    # `python -I` 不把脚本所在目录放进 sys.path，手动加进来才能 import 同目录模块。
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import openai_client as oa

    api_key = os.environ.get(oa.ENV_API_KEY, "").strip()
    base_url = os.environ.get(oa.ENV_API_BASE_URL, "").strip()
    model = os.environ.get(oa.ENV_API_MODEL, "").strip()
    missing = [n for n, v in (("接口地址", base_url), ("API Key", api_key),
                              ("重新描述模型名", model)) if not v]
    # noqa: E501（下面三个 getenv 的变量名定义在 openai_client，两边共用一份）
    if missing:
        print("recaption failed: API 重新描述未配置，缺少" + "、".join(missing),
              file=sys.stderr)
        sys.exit(1)
    try:
        timeout = float(os.environ.get(oa.ENV_API_TIMEOUT, "") or oa.DEFAULT_TIMEOUT)
    except ValueError:
        timeout = oa.DEFAULT_TIMEOUT

    try:
        return oa.chat(
            oa.vision_message(prompt, load_prompts()["system"],
                              load_and_resize(image_path)),
            base_url=base_url, api_key=api_key, model=model, timeout=timeout)
    except oa.OpenAIError as e:
        print(f"recaption failed: {e}", file=sys.stderr)
        sys.exit(1)


def run_recaption(image_path: str, mode: str, out_path: str, dry_run: bool = False,
                  backend: str = "local") -> None:
    """Re-caption one image in the given mode, writing prose to out_path.

    backend="local" loads ToriiGate in this process; backend="api" calls an
    OpenAI-compatible endpoint. 后处理（剥开场冒号、去思考段、清洗链）两种后端
    共用，保证不同来源的描述风格一致、角色名不泄漏。

    dry_run (or env RECAPTION_DRY_RUN=1) short-circuits: no model loading, a fixed
    string is written to out_path. Any model/inference error is printed to stderr
    and the process exits non-zero.
    """
    prompt = load_prompts().get(mode)
    if not prompt:
        raise ValueError(
            f"未知重写模式: {mode!r}（可选: {', '.join(sorted(MODE_PROMPTS))}）"
        )

    if dry_run or os.environ.get("RECAPTION_DRY_RUN") == "1":
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(DRY_RUN_TEXT)
        return

    if backend == "api":
        text = _caption_api(prompt, image_path)
    else:
        text = _caption_local(prompt, image_path)

    if text.startswith(": "):
        text = text[2:]
    text = text.strip()
    text = re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.DOTALL).strip()

    # 跑和工作流里 CaptionClean 一样的清洗链，把 "The image features..." 开头、
    # 命名泄漏、评价句这些提示词管不住的东西后处理掉。keep_paragraphs=True 保留
    # 段落空行，符合编辑器散文审阅的多段呈现（工作流是单行落盘，这里不同）。
    text = process(text, keep_paragraphs=True)

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)


def main(argv=None) -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="One-shot ToriiGate image re-captioning subprocess.")
    parser.add_argument("--image", required=True, help="Absolute path to the image.")
    parser.add_argument("--mode", required=True,
                        choices=sorted(MODE_PROMPTS),
                        help="Prompt mode: character or style.")
    parser.add_argument("--out", required=True,
                        help="File to write the prose into (UTF-8).")
    parser.add_argument("--backend", choices=("local", "api"), default="local",
                        help="local: ToriiGate in this process; api: OpenAI-compatible "
                             "endpoint (connection passed via environment).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Write a fixed string without loading the model.")
    args = parser.parse_args(argv)
    run_recaption(args.image, args.mode, args.out, dry_run=args.dry_run,
                  backend=args.backend)


if __name__ == "__main__":
    main()
