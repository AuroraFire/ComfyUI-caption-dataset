"""Image format conversion and inspection for the caption dataset editor.

The module owns all Pillow-specific behavior so routes only validate requests,
stage previews, and coordinate dataset updates.  Conversion is intentionally
limited to encoding changes: no resizing, cropping, or free-form color edits.
"""

from __future__ import annotations

import hashlib
import io
import os
import re


TARGETS = ("png", "jpg", "webp")
TARGET_FORMATS = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP"}
TARGET_MIMES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
DEFAULT_QUALITY = 90
DEFAULT_BACKGROUND = "#ffffff"
_HEX6_RE = re.compile(r"^#[0-9a-f]{6}$")
_HEX3_RE = re.compile(r"^#[0-9a-f]{3}$")


class ImageConvertError(Exception):
    """User-readable conversion error with a stable machine-readable code."""

    def __init__(self, code: str, message: str, *, info: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.info = info or {}


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _normalize_background(value) -> str:
    raw = str(value or DEFAULT_BACKGROUND).strip().lower()
    if _HEX3_RE.fullmatch(raw):
        return "#" + "".join(ch * 2 for ch in raw[1:])
    if _HEX6_RE.fullmatch(raw):
        return raw
    raise ImageConvertError("invalid_background", "背景色必须是 #RRGGBB 格式")


def normalize_options(raw: dict | None) -> dict:
    """Validate and normalize conversion options shared by single and batch paths."""
    raw = raw if isinstance(raw, dict) else {}
    target_raw = str(raw.get("target") or "").strip().lower()
    if target_raw in ("jpg", "jpeg"):
        target = "jpg"
    elif target_raw in TARGETS:
        target = target_raw
    else:
        raise ImageConvertError("invalid_target", "请选择目标格式（PNG / JPEG / WebP）")

    try:
        quality = int(raw.get("quality", DEFAULT_QUALITY))
    except (TypeError, ValueError) as exc:
        raise ImageConvertError("invalid_quality", "质量必须是 1–100 的整数") from exc
    if quality < 1 or quality > 100:
        raise ImageConvertError("invalid_quality", "质量必须在 1–100 之间")

    return {
        "target": target,
        "quality": quality,
        "lossless": bool(_as_bool(raw.get("lossless")) and target == "webp"),
        "background": _normalize_background(raw.get("background")),
        "allow_first_frame": _as_bool(raw.get("allow_first_frame")),
    }


def _background_rgb(value: str) -> tuple[int, int, int]:
    raw = _normalize_background(value)
    return int(raw[1:3], 16), int(raw[3:5], 16), int(raw[5:7], 16)


def _warning(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def _high_bit_depth(mode: str) -> bool:
    return str(mode or "").startswith("I;16") or mode in ("I", "F")


def _has_alpha(im) -> bool:
    if im.mode in ("RGBA", "LA", "PA"):
        return True
    try:
        if bool(getattr(im, "has_transparency_data", False)):
            return True
    except Exception:
        pass
    return "transparency" in getattr(im, "info", {})


def _exif_orientation(im) -> int:
    try:
        exif = im.getexif()
        return int(exif.get(0x0112, 1) or 1)
    except Exception:
        return 1


def _image_info(im, *, image: str, size: int, mtime_ns: int) -> dict:
    frames = int(getattr(im, "n_frames", 1) or 1)
    animated = bool(getattr(im, "is_animated", False)) or frames > 1
    orientation = _exif_orientation(im)
    width, height = int(im.width), int(im.height)
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    return {
        "image": image,
        "format": str(im.format or "").upper(),
        "mode": im.mode,
        "width": width,
        "height": height,
        "frames": frames,
        "animated": animated,
        "transparent": _has_alpha(im),
        "high_bit_depth": _high_bit_depth(im.mode),
        "exif_orientation": orientation,
        "has_icc": bool(getattr(im, "info", {}).get("icc_profile")),
        "size": int(size),
        "mtime_ns": int(mtime_ns),
    }


def inspect_image(path: str) -> dict:
    """Read image metadata without modifying the file."""
    from PIL import Image

    try:
        st = os.stat(path)
        with Image.open(path) as im:
            return _image_info(im, image=os.path.basename(path),
                               size=st.st_size, mtime_ns=st.st_mtime_ns)
    except Exception as exc:
        raise ImageConvertError("unreadable", f"无法读取图片: {exc}") from exc


def _common_warnings(info: dict, opts: dict) -> list[dict]:
    warnings = []
    fmt = str(info.get("format") or "").upper()
    mode = str(info.get("mode") or "")
    if info.get("animated"):
        warnings.append(_warning(
            "first_frame_only",
            f"仅转换第一帧（原图共 {info.get('frames') or 1} 帧/页）"))
    if int(info.get("exif_orientation") or 1) != 1:
        warnings.append(_warning("exif_rotated", "已按 EXIF 方向固化显示朝向"))
    if info.get("high_bit_depth"):
        warnings.append(_warning(
            "bit_depth_reduced",
            f"源图为高位深（{mode or '未知'}），输出会转为 8 位"))
    if opts["target"] == "jpg" and info.get("transparent"):
        warnings.append(_warning(
            "alpha_flattened",
            f"透明区域将铺到背景色 {opts['background']}"))
    src_is_jpg = fmt in ("JPEG", "MPO")
    src_is_webp = fmt == "WEBP"
    if ((opts["target"] == "jpg" and src_is_jpg)
            or (opts["target"] == "webp" and not opts["lossless"] and src_is_webp)):
        warnings.append(_warning(
            "same_format_lossy",
            "目标与原图同为有损格式，重压会产生代际损失"))
    if mode and mode not in ("1", "L", "LA", "RGB", "RGBA", "P", "I;16", "I;16B",
                             "I;16L", "I;16N", "I", "F"):
        warnings.append(_warning(
            "color_converted",
            f"源色彩模式 {mode} 会转换为适合训练数据集的 8 位模式"))
    return warnings


def plan_warnings(info: dict, raw_options: dict | None) -> tuple[dict, list[dict]]:
    """Return normalized options and plan-level warnings for an inspected image."""
    opts = normalize_options(raw_options)
    return opts, _common_warnings(info, opts)


def plan_image(path: str, raw_options: dict | None) -> dict:
    """Return a read-only conversion plan entry for one image."""
    opts = normalize_options(raw_options)
    info = inspect_image(path)
    warnings = _common_warnings(info, opts)
    status = "ready"
    reason_code = ""
    reason = ""
    if info.get("animated") and not opts["allow_first_frame"]:
        status = "blocked"
        reason_code = "animated"
        reason = "检测到动图或多页图片；勾选「仅转换第一帧」后才会处理"
    return {
        **info,
        "status": status,
        "reason_code": reason_code,
        "reason": reason,
        "warnings": warnings,
    }


def _to_8bit_gray(im):
    from PIL import Image

    try:
        import numpy as np

        arr = np.asarray(im)
        if arr.dtype == np.uint16:
            out = (arr >> 8).astype(np.uint8)
        elif arr.dtype.kind in ("i", "u"):
            if arr.size and int(arr.max()) > 255:
                lo = int(arr.min())
                hi = int(arr.max())
                if lo >= 0 and hi <= 65535:
                    out = (arr.astype(np.uint32) >> 8).astype(np.uint8)
                else:
                    scale = 255.0 / (hi - lo) if hi > lo else 0.0
                    out = np.clip((arr.astype(np.float64) - lo) * scale,
                                  0, 255).astype(np.uint8)
            else:
                out = np.clip(arr, 0, 255).astype(np.uint8)
        elif arr.dtype.kind == "f":
            lo = float(arr.min())
            hi = float(arr.max())
            if lo >= 0.0 and hi <= 1.0:
                out = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
            elif lo >= 0.0 and hi <= 255.0:
                out = np.clip(arr, 0, 255).astype(np.uint8)
            else:
                scale = 255.0 / (hi - lo) if hi > lo else 0.0
                out = np.clip((arr.astype(np.float64) - lo) * scale,
                              0, 255).astype(np.uint8)
        else:
            out = arr.astype(np.uint8)
        return Image.fromarray(out)
    except Exception:
        return im.convert("L")


def _cmyk_to_rgb(im, icc_profile: bytes | None):
    try:
        from PIL import ImageCms

        if not icc_profile:
            return im.convert("RGB"), None
        src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
        dst_profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        out = ImageCms.profileToProfile(im, src_profile, dst_profile, outputMode="RGB")
        return out, dst_profile.tobytes()
    except Exception:
        return im.convert("RGB"), None


def _prepare_image(frame, src_mode: str, src_icc: bytes | None,
                   opts: dict, warnings: list[dict]):
    from PIL import Image

    target = opts["target"]
    output_icc = src_icc
    transparent = False

    if src_mode.startswith("I;16") or src_mode in ("I", "F"):
        prepared = _to_8bit_gray(frame)
    elif src_mode == "1":
        prepared = frame.convert("L")
    elif src_mode in ("L", "LA", "RGB", "RGBA"):
        if src_mode == "L" and "transparency" in frame.info:
            prepared = frame.convert("LA")
        elif src_mode == "RGB" and "transparency" in frame.info:
            prepared = frame.convert("RGBA")
        else:
            prepared = frame
    elif src_mode == "P":
        prepared = frame.convert("RGBA") if _has_alpha(frame) else frame.convert("RGB")
    elif src_mode == "CMYK":
        prepared, output_icc = _cmyk_to_rgb(frame, src_icc)
        warnings.append(_warning("color_converted", "CMYK 图片已转换为 RGB"))
    else:
        prepared = frame.convert("RGBA" if _has_alpha(frame) else "RGB")
        warnings.append(_warning(
            "color_converted", f"源色彩模式 {src_mode} 已转换为 RGB"))

    if prepared.mode in ("RGBA", "LA"):
        try:
            transparent = prepared.getchannel("A").getextrema()[0] < 255
        except Exception:
            transparent = True

    if target == "jpg" and transparent:
        rgba = prepared.convert("RGBA")
        bg_rgb = _background_rgb(opts["background"])
        background = Image.new("RGBA", rgba.size, bg_rgb + (255,))
        prepared = Image.alpha_composite(background, rgba).convert("RGB")
        warnings.append(_warning(
            "alpha_flattened",
            f"透明区域已铺到背景色 {opts['background']}"))
    elif target == "jpg" and prepared.mode == "LA":
        prepared = prepared.convert("L")
    elif target == "jpg" and prepared.mode == "RGBA":
        prepared = prepared.convert("RGB")
    elif target == "webp":
        if prepared.mode == "L":
            prepared = prepared.convert("RGB")
        elif prepared.mode == "LA":
            prepared = prepared.convert("RGBA")
        elif prepared.mode not in ("RGB", "RGBA"):
            prepared = prepared.convert("RGBA" if transparent else "RGB")
    elif target == "png" and prepared.mode not in ("L", "LA", "RGB", "RGBA"):
        prepared = prepared.convert("RGBA" if transparent else "RGB")

    prepared.info = {}
    return prepared, output_icc, transparent


def _save_image(prepared, opts: dict, icc_profile: bytes | None) -> bytes:
    out = io.BytesIO()
    kwargs = {}
    if icc_profile:
        kwargs["icc_profile"] = icc_profile
    target = opts["target"]
    try:
        if target == "png":
            prepared.save(out, format="PNG", optimize=True, **kwargs)
        elif target == "jpg":
            prepared.save(out, format="JPEG", quality=opts["quality"],
                          optimize=True, **kwargs)
        else:
            prepared.save(
                out, format="WEBP",
                quality=opts["quality"] if not opts["lossless"] else 100,
                lossless=bool(opts["lossless"]), method=4, **kwargs)
    except Exception as exc:
        raise ImageConvertError("encode_failed", f"编码失败: {exc}") from exc
    return out.getvalue()


def convert_bytes(raw: bytes, raw_options: dict | None, *,
                  image: str = "", mtime_ns: int = 0) -> dict:
    """Convert an in-memory image and return encoded bytes plus a report."""
    from PIL import Image, ImageOps

    if not raw:
        raise ImageConvertError("empty", "源图片为空")
    opts = normalize_options(raw_options)
    try:
        opened = Image.open(io.BytesIO(raw))
    except Exception as exc:
        raise ImageConvertError("unreadable", f"无法读取图片: {exc}") from exc

    with opened as im:
        src_info = _image_info(im, image=image, size=len(raw), mtime_ns=mtime_ns)
        if src_info["animated"] and not opts["allow_first_frame"]:
            raise ImageConvertError(
                "animated",
                "检测到动图或多页图片；请勾选「仅转换第一帧」后再试",
                info=src_info)
        warnings = _common_warnings(src_info, opts)
        orientation = src_info["exif_orientation"]
        source_icc = im.info.get("icc_profile")
        source_transparency = im.info.get("transparency")
        src_mode = im.mode

        if src_info["animated"]:
            try:
                im.seek(0)
            except Exception:
                pass
        try:
            im.load()
        except Exception as exc:
            raise ImageConvertError("unreadable", f"无法解码图片: {exc}") from exc

        try:
            frame = ImageOps.exif_transpose(im)
        except Exception:
            frame = im
        frame = frame.copy()
        if source_transparency is not None and frame.mode == "P":
            frame.info["transparency"] = source_transparency

        prepared, output_icc, transparent = _prepare_image(
            frame, src_mode, source_icc, opts, warnings)
        if orientation != 1 and not any(w["code"] == "exif_rotated" for w in warnings):
            warnings.append(_warning("exif_rotated", "已按 EXIF 方向固化显示朝向"))

        width, height = prepared.size
        out_mode = prepared.mode
        blob = _save_image(prepared, opts, output_icc)

    src_info["transparent"] = transparent
    src_info["width"] = int(src_info["width"])
    src_info["height"] = int(src_info["height"])
    size = len(blob)
    warnings = [w for w in warnings if not (
        w["code"] == "alpha_flattened" and not transparent
        and opts["target"] == "jpg")]
    deduped = []
    seen_codes = set()
    for warning in warnings:
        code = warning.get("code")
        if code in seen_codes:
            continue
        seen_codes.add(code)
        deduped.append(warning)
    warnings = deduped
    if size > len(raw):
        warnings.append(_warning(
            "larger",
            f"转换后文件更大（{len(raw)} → {size} 字节）"))
    return {
        "bytes": blob,
        "source_md5": hashlib.md5(raw).hexdigest(),
        "source": src_info,
        "source_size": len(raw),
        "target": opts["target"],
        "ext": opts["target"],
        "format": TARGET_FORMATS[opts["target"]],
        "mime": TARGET_MIMES[opts["target"]],
        "size": size,
        "width": int(width),
        "height": int(height),
        "mode": out_mode,
        "no_change": blob == raw,
        "warnings": warnings,
        "options": opts,
    }


def convert_path(path: str, raw_options: dict | None) -> dict:
    """Read a file once, convert it, and include its content signature."""
    try:
        st = os.stat(path)
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise ImageConvertError("read_error", f"读取图片失败: {exc}") from exc
    try:
        st = os.stat(path)
    except OSError:
        pass
    result = convert_bytes(
        raw, raw_options, image=os.path.basename(path), mtime_ns=st.st_mtime_ns)
    result["source_mtime_ns"] = int(st.st_mtime_ns)
    result["source_image"] = os.path.basename(path)
    return result
