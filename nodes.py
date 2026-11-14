"""Dataset captioning helpers: resume where the last run stopped.

ComfyUI's stock folder loaders have no cursor: `LoadImagesFromPath` can only take the
first N files, so a second queue run re-reads the same N images. Captioning a LoRA dataset
needs the opposite: each run should pick up where the previous one stopped, and must never
clobber a caption that already exists.

Progress is derived from the filesystem rather than stored anywhere: an image counts as
done when its caption file exists and is non-empty. Deleting one caption puts that image
back in the queue, which is how a single bad caption gets retried.

The stock `SaveStringToTextNode` appends when the target file already exists, so it cannot
be used for re-captioning; `SaveCaptionText` here always writes the file whole.
"""

import os
import re

import numpy as np
import torch
from PIL import Image, ImageOps

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif")
# A caption shorter than this counts as a failed write, not finished work.
MIN_CAPTION_BYTES = 2


def _natural_key(name):
    """Sort 2.png before 10.png, the way a human reads a numbered dataset."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def _list_images(image_dir):
    try:
        entries = os.listdir(image_dir)
    except OSError as e:
        raise Exception(f"无法读取图片目录: {image_dir} ({e})")
    images = [
        f for f in entries
        if os.path.splitext(f)[1].lower() in IMAGE_EXTS
        and os.path.isfile(os.path.join(image_dir, f))
    ]
    images.sort(key=_natural_key)
    return images


def _caption_path(caption_dir, stem, extension):
    return os.path.join(caption_dir, f"{stem}.{extension}")


def _is_captioned(caption_dir, stem, extension):
    try:
        return os.path.getsize(_caption_path(caption_dir, stem, extension)) > MIN_CAPTION_BYTES
    except OSError:
        return False


def _load_image(path, max_side):
    """One RGB tensor shaped [1, H, W, 3], downscaled when it exceeds max_side."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        w, h = im.size
        if max_side > 0 and max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        arr = np.array(im).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None,]


class CaptionDatasetLoader:
    """Pick up the next batch of images that still need a caption."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image_dir": ("STRING", {
                    "default": "",
                    "tooltip": "原图所在文件夹。",
                }),
                "batch_size": ("INT", {
                    "default": 5, "min": 1, "max": 999, "step": 1,
                    "tooltip": "本次最多取几张。取完后再次排队会接着取下一批。",
                }),
                "extension": ("STRING", {
                    "default": "txt",
                    "tooltip": "字幕文件扩展名，与保存节点保持一致。",
                }),
                "skip_captioned": ("BOOLEAN", {
                    "default": True,
                    "label_on": "只取未标注",
                    "label_off": "全部重标",
                    "tooltip": "开：已有非空字幕的图片直接跳过，批量跑多次不会覆盖旧结果。"
                               "关：从第一张开始全部重标（会覆盖已完成的字幕）。",
                }),
            },
            "optional": {
                "caption_dir": ("STRING", {
                    "default": "",
                    "tooltip": "字幕 txt 所在文件夹。留空 = 与图片同目录。"
                               "要和「保存字幕」节点用同一个文件夹，本节点会把解析后的路径传给它。",
                }),
                "max_side": ("INT", {
                    "default": 1536, "min": 0, "max": 8192, "step": 64,
                    "tooltip": "送进多模态模型前把长边压到这个像素数，0 = 不缩放。"
                               "原图很大时压一下能明显省时省显存。",
                }),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING", "STRING", "INT")
    RETURN_NAMES = ("images", "file_names", "字幕目录", "进度", "剩余数量")
    OUTPUT_IS_LIST = (True, True, False, False, False)
    FUNCTION = "load_batch"
    CATEGORY = "caption"

    @classmethod
    def IS_CHANGED(cls, image_dir, batch_size, extension, skip_captioned,
                   caption_dir="", max_side=1536):
        # Always re-scan: the caption folder changes between runs, so a cached result
        # would hand back the batch that was just finished.
        return float("NaN")

    def load_batch(self, image_dir, batch_size, extension, skip_captioned,
                   caption_dir="", max_side=1536):
        image_dir = os.path.normpath((image_dir or "").strip().strip('"'))
        caption_dir = (caption_dir or "").strip().strip('"') or image_dir
        caption_dir = os.path.normpath(caption_dir)
        extension = (extension or "txt").strip().lstrip(".")

        if not image_dir or image_dir == ".":
            raise Exception("请在「待标注图片」节点里填写 image_dir（原图文件夹）。")
        if not os.path.isdir(image_dir):
            raise Exception(f"图片目录不存在: {image_dir}")
        if not os.path.isdir(caption_dir):
            try:
                os.makedirs(caption_dir, exist_ok=True)
            except OSError as e:
                raise Exception(f"字幕目录无法创建: {caption_dir} ({e})")

        all_images = _list_images(image_dir)
        if not all_images:
            raise Exception(f"目录里没有图片: {image_dir}")

        if skip_captioned:
            pending = [
                f for f in all_images
                if not _is_captioned(caption_dir, os.path.splitext(f)[0], extension)
            ]
        else:
            pending = list(all_images)

        total = len(all_images)
        done = total - len(pending)

        if not pending:
            raise Exception(
                f"✅ 全部标注完成：{total} 张图片都已有字幕，本次没有执行。"
                f"要重做某一张，删掉它的 {extension} 文件再排一次；"
                f"要整批重标，把「只取未标注」关掉。"
            )

        batch = pending[:batch_size]
        remaining = len(pending) - len(batch)

        images, names, bad = [], [], []
        for fname in batch:
            try:
                images.append(_load_image(os.path.join(image_dir, fname), max_side))
                names.append(os.path.splitext(fname)[0])
            except Exception as e:  # a corrupt file must not stop the batch
                bad.append(f"{fname} ({e})")

        if not images:
            raise Exception("本批图片都读不出来: " + "; ".join(bad))

        status = (f"共 {total} 张｜已标注 {done} 张｜本次 {len(images)} 张｜剩余 {remaining} 张")
        if bad:
            status += f"｜跳过坏图 {len(bad)} 张: {'; '.join(bad)}"
        print(f"[caption-dataset] 图片目录: {image_dir}")
        print(f"[caption-dataset] 字幕目录: {caption_dir}")
        print(f"[caption-dataset] {status}")
        print(f"[caption-dataset] 本次: {', '.join(names)}")

        return (images, names, caption_dir, status, remaining)


class SaveCaptionText:
    """Write one caption file per image, always as a whole file (never append)."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "text": ("STRING", {"forceInput": True}),
                "file_name": ("STRING", {"forceInput": True}),
                "caption_dir": ("STRING", {"forceInput": True}),
                "extension": ("STRING", {"default": "txt"}),
            },
            "optional": {
                "encoding": (["utf-8", "gbk", "utf-16", "ascii"], {"default": "utf-8"}),
            },
        }

    RETURN_TYPES = ("STRING", "INT")
    RETURN_NAMES = ("本次结果", "写入数量")
    FUNCTION = "save"
    CATEGORY = "caption"
    INPUT_IS_LIST = True
    OUTPUT_NODE = True

    def save(self, text, file_name, caption_dir, extension, encoding="utf-8"):
        caption_dir = caption_dir[0] if isinstance(caption_dir, list) else caption_dir
        extension = extension[0] if isinstance(extension, list) else extension
        encoding = encoding[0] if isinstance(encoding, list) else encoding
        extension = (extension or "txt").strip().lstrip(".")

        caption_dir = os.path.normpath((caption_dir or "").strip().strip('"'))
        if not caption_dir or caption_dir == ".":
            raise Exception("「保存字幕」没收到字幕目录，请把「待标注图片」的『字幕目录』接到它上面。")
        os.makedirs(caption_dir, exist_ok=True)

        texts = text if isinstance(text, list) else [text]
        names = file_name if isinstance(file_name, list) else [file_name]
        if len(texts) != len(names):
            raise Exception(
                f"字幕条数（{len(texts)}）和文件名条数（{len(names)}）对不上，"
                f"检查「Caption Clean」到本节点之间的连线。"
            )

        written, skipped = [], []
        for body, name in zip(texts, names):
            stem = os.path.splitext(str(name))[0]
            if body is None or not str(body).strip():
                skipped.append(stem)
                continue
            path = _caption_path(caption_dir, stem, extension)
            with open(path, "w", encoding=encoding, newline="\n") as f:
                f.write(str(body).strip() + "\n")
            written.append(stem)

        summary = f"写入 {len(written)} 条字幕 → {caption_dir}"
        if skipped:
            summary += f"｜空内容跳过 {len(skipped)} 条: {', '.join(skipped)}"
            print(f"[caption-dataset] 空内容跳过: {', '.join(skipped)}")
        print(f"[caption-dataset] {summary}")
        print(f"[caption-dataset] 已写入: {', '.join(written) if written else '(无)'}")

        return (summary, len(written))


class CaptionProgressReport:
    """One progress line, read-only, cheap enough to keep on the canvas."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image_dir": ("STRING", {"default": ""}),
                "extension": ("STRING", {"default": "txt"}),
            },
            "optional": {
                "caption_dir": ("STRING", {"default": ""}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("进度",)
    FUNCTION = "report"
    CATEGORY = "caption"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("NaN")

    def report(self, image_dir, extension, caption_dir=""):
        image_dir = os.path.normpath((image_dir or "").strip().strip('"'))
        caption_dir = os.path.normpath((caption_dir or "").strip().strip('"') or image_dir)
        extension = (extension or "txt").strip().lstrip(".")
        if not image_dir or not os.path.isdir(image_dir):
            text = f"图片目录无效: {image_dir}"
        else:
            all_images = _list_images(image_dir)
            done = sum(
                1 for f in all_images
                if _is_captioned(caption_dir, os.path.splitext(f)[0], extension)
            )
            text = f"共 {len(all_images)} 张｜已标注 {done} 张｜待标注 {len(all_images) - done} 张"
        print(f"[caption-dataset] {text}")
        return (text,)


NODE_CLASS_MAPPINGS = {
    "CaptionDatasetLoader": CaptionDatasetLoader,
    "SaveCaptionText": SaveCaptionText,
    "CaptionProgressReport": CaptionProgressReport,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "CaptionDatasetLoader": "待标注图片（断点续跑）",
    "SaveCaptionText": "保存字幕（不覆盖已完成）",
    "CaptionProgressReport": "标注进度",
}
