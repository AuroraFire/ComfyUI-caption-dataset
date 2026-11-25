"""Standalone subprocess entry point: re-caption one image with ToriiGate.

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
- Never name a specific character, franchise, series, artist, or work (no "Lucario", "Pokemon", "Dagasi").
- Never mention art style, medium, rendering, quality, signature, watermark, or the artist.
- Never evaluate or interpret. No atmosphere, mood, feeling, emotion, tension, beauty, elegance, energy, narrative, or what the image "invites", "suggests", "conveys", "evokes", "creates a sense of" or "adds a pop of color" to.
- Do not read the subject's mental state off the face. Report the face factually: eyes open or closed, mouth open or closed, tongue visible or not, blush present or not.
- No commentary on what the image is for, who it appeals to, or how it was made."""

MODE_PROMPTS = {
    "character": CHARACTER_PROMPT,
    "style": STYLE_PROMPT,
}

DRY_RUN_TEXT = "A goat woman stands in a stone corridor.\n\nShe wears a dark cloak."


def build_messages(prompt: str, image_path: str) -> list:
    """Build a llama-cpp chat message list: system + one multimodal user message."""
    b64 = base64.b64encode(load_and_resize(image_path)).decode("ascii")
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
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


def run_recaption(image_path: str, mode: str, out_path: str, dry_run: bool = False) -> None:
    """Re-caption one image in the given mode, writing prose to out_path.

    dry_run (or env RECAPTION_DRY_RUN=1) short-circuits: no model loading, a fixed
    string is written to out_path. Otherwise loads llama_cpp lazily (it prints 4
    banner lines to stdout) and runs one completion. Any model/inference error is
    printed to stderr and the process exits non-zero.
    """
    prompt = MODE_PROMPTS.get(mode)
    if prompt is None:
        raise ValueError(
            f"未知重写模式: {mode!r}（可选: {', '.join(sorted(MODE_PROMPTS))}）"
        )

    if dry_run or os.environ.get("RECAPTION_DRY_RUN") == "1":
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(DRY_RUN_TEXT)
        return

    # Imported lazily: llama_cpp prints 4 banner lines to stdout on import, and the
    # module must stay importable by tests without that noise or the heavy load.
    from llama_cpp import Llama
    from llama_cpp.llama_chat_format import Qwen35ChatHandler

    model_path = os.environ.get("RECAPTION_MODEL")
    mmproj = os.environ.get("RECAPTION_MMPROJ")
    if not model_path or not mmproj:
        models_dir = _models_dir()
        model_path = model_path or os.path.join(models_dir, "ToriiGate-0.5_Q5_K_L.gguf")
        mmproj = mmproj or os.path.join(models_dir, "mmproj_BF16.gguf")

    try:
        handler = Qwen35ChatHandler(clip_model_path=mmproj, verbose=False,
                                    enable_thinking=False)
        llm = Llama(model_path=model_path, chat_handler=handler,
                    n_gpu_layers=-1, n_ctx=4096, verbose=False)
        result = llm.create_chat_completion(
            messages=build_messages(prompt, image_path),
            seed=1234,
            max_tokens=1536,
        )
        text = result["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"recaption failed: {e}", file=sys.stderr)
        sys.exit(1)

    if text.startswith(": "):
        text = text[2:]
    text = text.strip()
    text = re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.DOTALL).strip()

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
    parser.add_argument("--dry-run", action="store_true",
                        help="Write a fixed string without loading the model.")
    args = parser.parse_args(argv)
    run_recaption(args.image, args.mode, args.out, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
