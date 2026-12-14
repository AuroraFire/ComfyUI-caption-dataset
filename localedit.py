"""局部编辑：把前端画出的区域渲染成 mask 与带标记的参考图。

Qwen-Image-2.1 的「圈圈 / 涂抹」只是**位置提示**，不是硬边界。要让区域外严格
不变，必须：

1. 区域并集作为 `noise_mask` 交给采样器（由 GH 编码节点处理）；
2. 生成后用原图在 mask 外做像素合成。

这个模块只做纯图像处理，不碰 ComfyUI、不读配置。前端传矢量数据（原图像素
坐标），后端在这里画出来——这样不必把几 MB 的标记图塞进 JSON，也便于单测。
"""

from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFilter

# 前端可用的颜色名。数量有限，方便 prompt 里用颜色称呼区域；前端会挑图片里
# 最少出现的几个，避免标记与画面主色混在一起。
COLORS = {
    "red": (255, 0, 0),
    "blue": (0, 96, 255),
    "green": (0, 204, 64),
    "yellow": (255, 210, 0),
    "magenta": (255, 0, 200),
    "cyan": (0, 210, 220),
    "orange": (255, 128, 0),
    "purple": (150, 60, 255),
}

MAX_REGIONS = 4
MAX_INSTRUCTION_CHARS = 500
MAX_STROKES = 200
MAX_POINTS = 2000
MAX_RECTS = 50


class LocalEditError(ValueError):
    """给用户看的输入错误（400）。"""


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _as_number(v, field: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise LocalEditError(f"{field} 必须是数字")
    return float(v)


def validate_regions(regions, width: int, height: int) -> list[dict]:
    """校验并规整前端传来的区域。返回像素坐标、颜色名、指令。"""
    if not isinstance(regions, list) or not regions:
        raise LocalEditError("请先标记至少一个区域")
    if len(regions) > MAX_REGIONS:
        raise LocalEditError(f"最多支持 {MAX_REGIONS} 个区域")

    cleaned = []
    used_colors = set()
    total_points = 0
    for i, raw in enumerate(regions, 1):
        if not isinstance(raw, dict):
            raise LocalEditError(f"第 {i} 个区域格式不对")
        color = str(raw.get("color") or "").strip().lower()
        if color not in COLORS:
            raise LocalEditError(f"第 {i} 个区域颜色无效：{color or '空'}")
        if color in used_colors:
            raise LocalEditError(f"第 {i} 个区域颜色重复：{color}")
        used_colors.add(color)

        instruction = str(raw.get("instruction") or "").strip()
        if not instruction:
            raise LocalEditError(f"第 {i} 个区域还没有填写指令")
        if len(instruction) > MAX_INSTRUCTION_CHARS:
            raise LocalEditError(
                f"第 {i} 个区域的指令太长（最多 {MAX_INSTRUCTION_CHARS} 字）")

        strokes_in = raw.get("strokes") or []
        rects_in = raw.get("rects") or []
        if not isinstance(strokes_in, list) or not isinstance(rects_in, list):
            raise LocalEditError(f"第 {i} 个区域的 strokes/rects 必须是列表")
        if len(strokes_in) > MAX_STROKES or len(rects_in) > MAX_RECTS:
            raise LocalEditError(f"第 {i} 个区域的笔画太多")

        strokes = []
        for s in strokes_in:
            if not isinstance(s, dict):
                raise LocalEditError(f"第 {i} 个区域有格式不对的笔画")
            brush = _as_number(s.get("width", 1), f"第 {i} 个区域笔刷宽度")
            points_in = s.get("points") or []
            if not isinstance(points_in, list) or not points_in:
                raise LocalEditError(f"第 {i} 个区域有空白笔画")
            total_points += len(points_in)
            if total_points > MAX_POINTS:
                raise LocalEditError("标记点太多，请减少笔画")
            points = []
            for p in points_in:
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    raise LocalEditError(f"第 {i} 个区域有格式不对的坐标")
                x = _clamp(_as_number(p[0], "x"), 0, width - 1)
                y = _clamp(_as_number(p[1], "y"), 0, height - 1)
                points.append((int(round(x)), int(round(y))))
            strokes.append({"width": int(round(_clamp(brush, 1, 200))),
                            "points": points})

        rects = []
        for r in rects_in:
            if not isinstance(r, dict):
                raise LocalEditError(f"第 {i} 个区域有格式不对的矩形")
            x = _clamp(_as_number(r.get("x"), "矩形 x"), 0, width - 1)
            y = _clamp(_as_number(r.get("y"), "矩形 y"), 0, height - 1)
            w = _as_number(r.get("w"), "矩形宽度")
            h = _as_number(r.get("h"), "矩形高度")
            if w <= 0 or h <= 0:
                raise LocalEditError(f"第 {i} 个区域的矩形尺寸无效")
            rects.append({
                "x": int(round(x)), "y": int(round(y)),
                "w": int(round(min(w, width - x))),
                "h": int(round(min(h, height - y))),
            })

        if not strokes and not rects:
            raise LocalEditError(f"第 {i} 个区域还没有画任何标记")
        cleaned.append({"color": color, "instruction": instruction,
                        "strokes": strokes, "rects": rects})
    return cleaned


def build_prompt(regions: list[dict]) -> str:
    """把区域指令拼成 Qwen 能读的提示词。颜色是唯一的位置称呼。"""
    lines = [
        "The second reference image is the same picture with colored marks.",
        "Use the colored marks only as location hints for where to edit.",
    ]
    for r in regions:
        lines.append(f"In the {r['color']} marked area: {r['instruction']}.")
    lines.append("Remove all colored marks from the result.")
    lines.append("Keep everything outside the marked areas unchanged.")
    return "\n".join(lines)


def _draw_stroke(draw: ImageDraw.ImageDraw, points, width: int, fill):
    if len(points) == 1:
        x, y = points[0]
        r = max(1, width // 2)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
        return
    draw.line(points, fill=fill, width=max(1, width), joint="curve")
    # PIL 的 line 没有圆头；只在首尾补圆，避免折线转弯处出现尖角。
    r = max(1, width // 2)
    for x, y in (points[0], points[-1]):
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def render(source_path: str, regions, out_dir: str) -> dict:
    """渲染 mask 与标记图到 `out_dir`，返回路径、PIL mask、prompt 与尺寸。"""
    try:
        with Image.open(source_path) as im:
            im.load()
            source_mode = im.mode
            source = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise LocalEditError(f"读取原图失败：{type(e).__name__}") from None

    width, height = source.size
    checked = validate_regions(regions, width, height)

    mask = Image.new("L", (width, height), 0)
    mask_draw = ImageDraw.Draw(mask)
    # 采样用的 mask 比绘制区域略大并羽化：Qwen 的编辑会向标记外扩散一点，
    # 给采样留出余量可以减少「刚出界就被截断」的接缝。
    expand = max(8, round(min(width, height) * 0.012))
    noise = Image.new("L", (width, height), 0)
    noise_draw = ImageDraw.Draw(noise)
    marked = source.copy()
    marked_draw = ImageDraw.Draw(marked)
    mark_width = max(3, round(min(width, height) / 280))

    for r in checked:
        rgb = COLORS[r["color"]]
        fill = rgb + (255,) if marked.mode == "RGBA" else rgb
        for s in r["strokes"]:
            _draw_stroke(mask_draw, s["points"], s["width"], 255)
            _draw_stroke(noise_draw, s["points"], s["width"] + expand * 2, 255)
            _draw_stroke(marked_draw, s["points"], mark_width, fill)
        for rect in r["rects"]:
            x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
            mask_draw.rectangle([x, y, x + w, y + h], fill=255)
            noise_draw.rectangle(
                [x - expand, y - expand, x + w + expand, y + h + expand], fill=255)
            marked_draw.rectangle([x, y, x + w, y + h], outline=fill,
                                  width=mark_width)
    noise = noise.filter(ImageFilter.GaussianBlur(radius=max(2, expand / 2)))

    os.makedirs(out_dir, exist_ok=True)
    mask_path = os.path.join(out_dir, "mask.png")
    marked_path = os.path.join(out_dir, "marked.png")
    noise.save(mask_path, "PNG")
    marked.save(marked_path, "PNG")

    return {
        "mask_path": mask_path,
        "marked_path": marked_path,
        "mask_image": mask,
        "prompt": build_prompt(checked),
        "source_size": [width, height],
        "source_mode": source_mode,
    }


def composite_result(blob: bytes, source_path: str, mask: Image.Image,
                     feather: int | None = None) -> tuple[bytes, tuple[int, int]]:
    """把模型结果按 mask 合成回原图；区域外取原图像素。

    mask 是原图尺寸的二值图（白=采纳模型结果）。先缩放模型输出到原图尺寸，
    再用轻微羽化的 mask 合成，避免硬边接缝。
    """
    try:
        with Image.open(io.BytesIO(blob)) as out_im:
            out_im.load()
            out = out_im.convert("RGBA")
    except Exception as e:  # noqa: BLE001
        raise LocalEditError(f"模型结果无法解析：{type(e).__name__}") from None
    try:
        with Image.open(source_path) as src_im:
            src_im.load()
            source_mode = src_im.mode
            src = src_im.convert("RGBA")
    except Exception as e:  # noqa: BLE001
        raise LocalEditError(f"读取原图失败：{type(e).__name__}") from None

    if out.size != src.size:
        out = out.resize(src.size, Image.LANCZOS)

    if mask.size != src.size:
        mask = mask.resize(src.size, Image.LANCZOS)
    if mask.mode != "L":
        mask = mask.convert("L")
    radius = max(2, round(min(src.size) * 0.006)) if feather is None else feather
    soft = mask.filter(ImageFilter.GaussianBlur(radius=radius))
    merged = Image.composite(out, src, soft)
    if source_mode != "RGBA":
        merged = merged.convert("RGB")

    buf = io.BytesIO()
    merged.save(buf, "PNG")
    return buf.getvalue(), merged.size