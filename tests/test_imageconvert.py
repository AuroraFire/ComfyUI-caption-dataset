"""Unit tests for imageconvert.py: format policy, metadata, alpha, animation, no-op."""

import importlib.util
import io
import os
import shutil
import sys
import tempfile
import types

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


try:
    from PIL import Image, ImageCms
    import numpy as np
except ModuleNotFoundError as exc:
    print(f"SKIP imageconvert tests: {exc}")
    sys.exit(0)

pkg = types.ModuleType("cdpack")
pkg.__path__ = [PKG]
sys.modules["cdpack"] = pkg
spec = importlib.util.spec_from_file_location(
    "cdpack.imageconvert", os.path.join(PKG, "imageconvert.py"))
ic = importlib.util.module_from_spec(spec)
sys.modules["cdpack.imageconvert"] = ic
setattr(pkg, "imageconvert", ic)
spec.loader.exec_module(ic)


def expect_error(fn, code=None):
    try:
        fn()
    except ic.ImageConvertError as exc:
        if code is None or exc.code == code:
            return exc
        return exc
    except Exception as exc:  # noqa: BLE001
        return exc
    return None


def save_bytes(im, fmt, **kwargs):
    buf = io.BytesIO()
    im.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def warning_codes(result):
    return {w.get("code") for w in (result.get("warnings") or [])}


tmp = tempfile.mkdtemp(prefix="cd_imgconvert_")
try:
    print("== 1. 参数校验 ==")
    err = expect_error(lambda: ic.normalize_options({"target": ""}))
    check("未选择目标格式报错", isinstance(err, ic.ImageConvertError)
          and err.code == "invalid_target", repr(err))

    opts = ic.normalize_options({
        "target": "jpeg", "quality": "85", "lossless": True,
        "background": "#abc", "allow_first_frame": "1"})
    check("jpeg 规范为 jpg", opts["target"] == "jpg", str(opts))
    check("质量转成整数", opts["quality"] == 85, str(opts))
    check("非 WebP 忽略无损", opts["lossless"] is False, str(opts))
    check("#RGB 规范为 #RRGGBB", opts["background"] == "#aabbcc", str(opts))
    check("首帧开关转布尔", opts["allow_first_frame"] is True, str(opts))

    for bad in (0, 101, "x"):
        err = expect_error(lambda b=bad: ic.normalize_options(
            {"target": "jpg", "quality": b}))
        check(f"非法质量 {bad} 报错",
              isinstance(err, ic.ImageConvertError)
              and err.code == "invalid_quality", repr(err))
    err = expect_error(lambda: ic.normalize_options(
        {"target": "png", "background": "red"}))
    check("非法背景色报错",
          isinstance(err, ic.ImageConvertError)
          and err.code == "invalid_background", repr(err))

    print("\n== 2. 透明 PNG 转 JPEG / WebP ==")
    rgba = Image.new("RGBA", (8, 6), (0, 0, 0, 0))
    rgba.putpixel((0, 0), (255, 0, 0, 255))
    png_bytes = save_bytes(rgba, "PNG")
    res = ic.convert_bytes(png_bytes, {
        "target": "jpg", "quality": 95, "background": "#00ff00"})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("输出为 JPEG / jpg", res["format"] == "JPEG" and res["ext"] == "jpg",
          str(res["format"]))
    check("JPEG 尺寸不变", out.size == (8, 6), str(out.size))
    check("透明区域铺绿底", out.mode == "RGB"
          and all(abs(c - e) < 25 for c, e in
                  zip(out.getpixel((7, 5)), (0, 255, 0))),
          str(out.getpixel((7, 5))))
    check("铺底有警告", "alpha_flattened" in warning_codes(res),
          str(res["warnings"]))

    res = ic.convert_bytes(png_bytes, {
        "target": "webp", "lossless": True})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("WebP 无损保留 alpha", out.mode == "RGBA"
          and out.getpixel((7, 5))[3] == 0, f"{out.mode} {out.getpixel((7,5))}")
    check("WebP 不报铺底", "alpha_flattened" not in warning_codes(res),
          str(res["warnings"]))

    res_lossy = ic.convert_bytes(png_bytes, {
        "target": "webp", "lossless": False, "quality": 80})
    out_lossy = Image.open(io.BytesIO(res_lossy["bytes"]))
    check("WebP 有损也保留透明通道",
          out_lossy.mode == "RGBA" and out_lossy.getpixel((7, 5))[3] == 0,
          f"{out_lossy.mode} {out_lossy.getpixel((7,5))}")

    rgb_trns = Image.new("RGB", (2, 1), (255, 0, 0))
    rgb_trns.putpixel((1, 0), (0, 255, 0))
    trns_bytes = save_bytes(rgb_trns, "PNG", transparency=(255, 0, 0))
    res = ic.convert_bytes(trns_bytes, {"target": "png"})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("RGB tRNS 透明色转成真正 alpha",
          out.mode == "RGBA" and out.getpixel((0, 0))[3] == 0
          and out.getpixel((1, 0))[3] == 255,
          f"{out.mode} {out.getpixel((0,0))} {out.getpixel((1,0))}")

    print("\n== 3. EXIF 方向与元数据 ==")
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x013B] = "secret artist"
    src = Image.new("RGB", (10, 4), (10, 20, 30))
    jpg_bytes = save_bytes(src, "JPEG", quality=90, exif=exif.tobytes())
    res = ic.convert_bytes(jpg_bytes, {"target": "png"})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("EXIF 方向 6 固化后尺寸旋转", out.size == (4, 10), str(out.size))
    check("报告旋转警告", "exif_rotated" in warning_codes(res),
          str(res["warnings"]))
    try:
        out_exif = out.getexif()
        artist = out_exif.get(0x013B)
    except Exception:
        artist = None
    check("输出不带原 EXIF 作者信息", artist in (None, ""), repr(artist))
    check("源格式为 JPEG", res["source"]["format"] == "JPEG",
          str(res["source"]))

    print("\n== 4. ICC 保留与非常规模式 ==")
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    rgb = Image.new("RGB", (5, 5), (100, 120, 140))
    icc_jpg = save_bytes(rgb, "JPEG", quality=90, icc_profile=srgb)
    res = ic.convert_bytes(icc_jpg, {"target": "png"})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("ICC 保留到 PNG", out.info.get("icc_profile") == srgb,
          str(len(out.info.get("icc_profile") or b"")))

    cmyk = Image.new("CMYK", (5, 5), (0, 255, 255, 0))
    cmyk_bytes = save_bytes(cmyk, "TIFF")
    res = ic.convert_bytes(cmyk_bytes, {"target": "png"})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("CMYK 输出 RGB", out.mode == "RGB", out.mode)
    check("CMYK 转换有提示", "color_converted" in warning_codes(res),
          str(res["warnings"]))

    print("\n== 5. 16 位灰度与灰度保留 ==")
    arr = (np.arange(16, dtype=np.uint16).reshape(4, 4) * 4096)
    gray16 = Image.fromarray(arr)
    gray16_bytes = save_bytes(gray16, "PNG")
    res = ic.convert_bytes(gray16_bytes, {"target": "png"})
    out = Image.open(io.BytesIO(res["bytes"]))
    pixels = list(out.get_flattened_data()) if hasattr(out, "get_flattened_data") \
        else list(out.getdata())
    check("16 位降为 8 位灰度", out.mode == "L", out.mode)
    check("16 位按比例缩放而非截断", pixels[:4] == [0, 16, 32, 48],
          str(pixels[:4]))
    check("高位深有提示", "bit_depth_reduced" in warning_codes(res),
          str(res["warnings"]))

    l_img = Image.new("L", (6, 4), 128)
    l_png = save_bytes(l_img, "PNG")
    res = ic.convert_bytes(l_png, {"target": "png"})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("灰度转 PNG 保持灰度", out.mode == "L", out.mode)
    res = ic.convert_bytes(l_png, {"target": "webp", "lossless": True})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("灰度转 WebP 使用 RGB 容器", out.mode == "RGB", out.mode)

    print("\n== 6. 动图与多页 ==")
    gif_path = os.path.join(tmp, "anim.gif")
    f1 = Image.new("RGB", (6, 4), "red")
    f2 = Image.new("RGB", (6, 4), "blue")
    f1.save(gif_path, format="GIF", save_all=True, append_images=[f2], duration=80)
    plan = ic.plan_image(gif_path, {"target": "png"})
    check("默认计划拦截动图",
          plan["status"] == "blocked" and plan["reason_code"] == "animated",
          str(plan))
    err = expect_error(lambda: ic.convert_path(gif_path, {"target": "png"}),
                       "animated")
    check("默认转换拒绝动图",
          isinstance(err, ic.ImageConvertError) and err.code == "animated",
          repr(err))

    plan = ic.plan_image(gif_path, {
        "target": "png", "allow_first_frame": True})
    check("显式允许后计划可转换", plan["status"] == "ready", str(plan))
    res = ic.convert_path(gif_path, {
        "target": "png", "allow_first_frame": True})
    out = Image.open(io.BytesIO(res["bytes"]))
    check("只输出第一帧", out.size == (6, 4) and out.getpixel((0, 0))[0] > 150,
          f"{out.size} {out.getpixel((0,0))}")
    check("首帧转换有警告", "first_frame_only" in warning_codes(res),
          str(res["warnings"]))

    print("\n== 7. 同格式有损、无变化、变大 ==")
    jpg_plain = save_bytes(Image.new("RGB", (12, 8), (90, 120, 140)),
                           "JPEG", quality=90)
    res = ic.convert_bytes(jpg_plain, {"target": "jpg", "quality": 85})
    check("JPEG→JPEG 报代际损失",
          "same_format_lossy" in warning_codes(res), str(res["warnings"]))

    png_plain = save_bytes(Image.new("RGB", (12, 8), (90, 120, 140)), "PNG")
    first = ic.convert_bytes(png_plain, {"target": "png"})
    second = ic.convert_bytes(first["bytes"], {"target": "png"})
    check("同一无元数据 PNG 再编码逐字节相同",
          second["no_change"] is True, f"{len(first['bytes'])} {len(second['bytes'])}")

    rng = np.random.default_rng(42)
    noisy = Image.fromarray(rng.integers(0, 256, (64, 64, 3), dtype=np.uint8))
    noisy_jpg = save_bytes(noisy, "JPEG", quality=20)
    res = ic.convert_bytes(noisy_jpg, {"target": "png"})
    check("输出更大时给出 larger 警告",
          len(res["bytes"]) > len(noisy_jpg)
          and "larger" in warning_codes(res),
          f"{len(noisy_jpg)} -> {len(res['bytes'])} {res['warnings']}")

    print("\n== 8. 只读检查与错误 ==")
    bad_path = os.path.join(tmp, "bad.png")
    with open(bad_path, "wb") as f:
        f.write(b"not an image")
    err = expect_error(lambda: ic.inspect_image(bad_path), "unreadable")
    check("损坏图片返回 unreadable",
          isinstance(err, ic.ImageConvertError) and err.code == "unreadable",
          repr(err))

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项：")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("全部通过")
