"""局部编辑的纯图像部分：区域校验、mask/标记图渲染、区域外合成。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_localedit.py
"""

import io
import os
import shutil
import sys
import tempfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根，源码所在
sys.path.insert(0, PKG)

import localedit as le  # noqa: E402

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


tmp = tempfile.mkdtemp(prefix="caption_localedit_test_")


def expect_error(name, fn, needle=""):
    try:
        fn()
        check(name, False, "没有抛错")
    except le.LocalEditError as e:
        check(name, needle in str(e), str(e))


try:
    W, H = 200, 120
    src_path = os.path.join(tmp, "src.png")
    src = Image.new("RGB", (W, H), (10, 20, 30))
    # 画一条亮色横线，便于确认标记图没有把原图整体改掉。
    for x in range(W):
        src.putpixel((x, H - 1), (250, 250, 250))
    src.save(src_path)

    region = {
        "color": "red",
        "instruction": "改成黑色头发",
        "strokes": [{"width": 10, "points": [[150, 20], [170, 40], [180, 20]]}],
        "rects": [{"x": 10, "y": 20, "w": 40, "h": 30}],
    }
    region2 = {
        "color": "blue",
        "instruction": "去掉手表",
        "strokes": [{"width": 8, "points": [[60, 80], [90, 80]]}],
        "rects": [],
    }

    print("1. 校验")
    clean = le.validate_regions([region, region2], W, H)
    check("两个区域通过", len(clean) == 2)
    check("坐标规整为整数",
          clean[0]["rects"][0] == {"x": 10, "y": 20, "w": 40, "h": 30},
          str(clean[0]["rects"]))
    expect_error("空列表报错", lambda: le.validate_regions([], W, H), "区域")
    expect_error("空指令报错",
                 lambda: le.validate_regions([{**region, "instruction": "  "}], W, H),
                 "指令")
    expect_error("非法颜色报错",
                 lambda: le.validate_regions([{**region, "color": "pink"}], W, H),
                 "颜色")
    expect_error("重复颜色报错",
                 lambda: le.validate_regions(
                     [region, {**region2, "color": "red"}], W, H), "重复")
    expect_error("没有标记报错",
                 lambda: le.validate_regions(
                     [{**region, "strokes": [], "rects": []}], W, H), "标记")
    expect_error("超过 4 个区域报错",
                 lambda: le.validate_regions(
                     [region, region2,
                      {**region2, "color": "green"},
                      {**region2, "color": "yellow"},
                      {**region2, "color": "cyan"}], W, H), "最多")

    print("\n2. 渲染 mask 与标记图")
    out_dir = os.path.join(tmp, "render")
    rendered = le.render(src_path, [region, region2], out_dir)
    check("mask 文件存在", os.path.isfile(rendered["mask_path"]))
    check("标记图文件存在", os.path.isfile(rendered["marked_path"]))
    check("prompt 含两个指令",
          "改成黑色头发" in rendered["prompt"] and "去掉手表" in rendered["prompt"],
          rendered["prompt"])
    check("prompt 按颜色称呼区域",
          "red marked area" in rendered["prompt"] and "blue marked area" in rendered["prompt"],
          rendered["prompt"])
    check("prompt 要求去掉彩色标记",
          "Remove all colored marks" in rendered["prompt"], rendered["prompt"])

    mask = Image.open(rendered["mask_path"]).convert("L")
    check("mask 尺寸等于原图", mask.size == (W, H), str(mask.size))
    check("矩形内部是白色", mask.getpixel((20, 30)) == 255,
          str(mask.getpixel((20, 30))))
    check("矩形外部是黑色", mask.getpixel((150, 100)) == 0,
          str(mask.getpixel((150, 100))))
    check("笔画位置被覆盖", mask.getpixel((75, 80)) > 0,
          str(mask.getpixel((75, 80))))

    marked = Image.open(rendered["marked_path"]).convert("RGB")
    check("标记图尺寸等于原图", marked.size == (W, H), str(marked.size))
    # 矩形左边框应被画成红色（允许抗锯齿/线宽带来的邻近值）。
    edge = marked.getpixel((10, 30))
    check("矩形边框带红色标记", edge[0] > 180 and edge[1] < 80 and edge[2] < 80,
          str(edge))
    # 远离标记的像素必须保持原图。
    check("未标记像素保持原样", marked.getpixel((150, 100)) == (10, 20, 30),
          str(marked.getpixel((150, 100))))

    print("\n3. 区域外合成")
    # 模型输出整张红色；合成后矩形外应回到原图 (10,20,30)。
    out = Image.new("RGB", (W, H), (200, 0, 0))
    buf = io.BytesIO()
    out.save(buf, "PNG")
    blob, size = le.composite_result(buf.getvalue(), src_path,
                                     rendered["mask_image"], feather=0)
    check("合成尺寸等于原图", size == (W, H), str(size))
    merged = Image.open(io.BytesIO(blob)).convert("RGB")
    check("mask 内采用模型结果", merged.getpixel((20, 30)) == (200, 0, 0),
          str(merged.getpixel((20, 30))))
    check("mask 外保持原图", merged.getpixel((150, 100)) == (10, 20, 30),
          str(merged.getpixel((150, 100))))
    check("原图底边像素也保持", merged.getpixel((150, H - 1)) == (250, 250, 250),
          str(merged.getpixel((150, H - 1))))

    # 模型输出尺寸不同：先缩放回原图再合成，区域外仍必须来自原图。
    small = Image.new("RGB", (W // 2, H // 2), (0, 200, 0))
    buf2 = io.BytesIO()
    small.save(buf2, "PNG")
    blob2, size2 = le.composite_result(buf2.getvalue(), src_path,
                                       rendered["mask_image"], feather=0)
    merged2 = Image.open(io.BytesIO(blob2)).convert("RGB")
    check("输出尺寸不同也能合回原图尺寸", size2 == (W, H), str(size2))
    check("缩放后 mask 外仍来自原图",
          merged2.getpixel((150, 100)) == (10, 20, 30),
          str(merged2.getpixel((150, 100))))

    print("\n4. 提示词与单区域")
    one = le.build_prompt(le.validate_regions([region2], W, H))
    check("单区域 prompt 也含颜色与指令",
          "blue marked area" in one and "去掉手表" in one
          and "Remove all colored marks" in one, one)

    print("\n" + "=" * 68)
    if failures:
        print(f"失败 {len(failures)} 项: {', '.join(failures)}")
        sys.exit(1)
    print("全部通过")
finally:
    shutil.rmtree(tmp, ignore_errors=True)