"""内置可下载模型目录（纯数据 + 纯函数，不联网、不写盘）。

所有条目 pin 到固定 commit revision 并记录精确字节数与 SHA256，下载地址只能由
这里查表拼出，绝不接受请求传来的仓库名、URL 或文件路径。
"""

from __future__ import annotations

import os

SOURCES = {
    "huggingface": "https://huggingface.co",
    "hf-mirror": "https://hf-mirror.com",
}
DEFAULT_SOURCE = "huggingface"

# WeMM 运行必需文件 + LICENSE 共 23 个文件：(相对文件名, 字节数, sha256)
_WEMM_FILES = [
    ("LICENSE", 21584, "b11527fe7f4001d1e9391cfe7824a05f7c194fa25e28714a4b382dfd9a4c909b"),
    ("chat_template.jinja", 7755, "273d8e0e683b885071fb17e08d71e5f2a5ddfb5309756181681de4f5a1822d80"),
    ("config.json", 6280, "10311c0ed6d37e1f48528f5b16bcf23166bd9b26bbb0c1797747948bdf696939"),
    ("config_sentence_transformers.json", 184, "e6b3f196dca5c86a1d19bf9b60c1171793bd383ce2b4587701228ac8c0d37e87"),
    ("configuration_qwen3_5.py", 36347, "8241706dd5719024ded7dd5aa800e8706558bb943f06a1a6b5ea9443368d8540"),
    ("decode_worker.py", 18836, "ee93d6876c85b1c532b904be7fe6c889bdb38a0fa3fa2e428368dc51b6254275"),
    ("embedding_output.py", 7360, "a5378a7385ac9229ed9253fd53a8a5d70ed21720c9ab5e7fcf212461842e4b5c"),
    ("generation_config.json", 117, "23a7ef3edf71c392c60617d6946dcb462ed2652a85b3d933a0b1afc504c253ab"),
    ("h5_modeling_bert.py", 50135, "3f62ed4924fab1acb9baacb0c27676b1dd59731218be28e7f2c6d49c3361955f"),
    ("h5_modeling_whisper.py", 69750, "30fb87637df9d2080af1843a2ee28c5403e08c85d931949610b6cbc093c0f3f8"),
    ("media_loader.py", 35875, "691b5d5d6f79960850589ec741597fe1a7b65dceacb17e1e9536c1550c95ec75"),
    ("model.safetensors", 1921263018, "31da1f3998c44fb90a5bcd4ae3be6c99ccfbaa96f36fb33f928cc52b91d93e34"),
    ("modeling_qwen3_5.py", 102901, "16f68fbccbd5f81fdddf6a2f3f2d4ac5697d2a53fb3d734e1f0c999793ea8e4f"),
    ("modeling_st_wemm.py", 7009, "1bfc1e418ce6b0ef3c116e50c3533e1846e88dad3ea3e5a157feec4b92cf1680"),
    ("modeling_wemm_embedding.py", 1392, "8e3715c37acb540d4d7dbb14d5a9477bc315b92d9049973d82091a8fad53d02b"),
    ("modules.json", 167, "c93e82cb6a2b1da02b0d2650db090b5f806d37cecddc63520dea7d8c433a6029"),
    ("preprocessor_config.json", 390, "27225450ac9c6529872ee1924fcb0962ff5634834f817040f444118116f4e516"),
    ("processing_wemm_embedding.py", 137348, "974566a2ea2857004062d5070d0d7f8be96d01e54dd9f9f9e343a61e49368591"),
    ("processor_config.json", 151, "d02a1468d5431efc819c7a081e1ba912eecb0edcf4d2de8897c0e79aae59b135"),
    ("sentence_bert_config.json", 1007, "5dde94628c5b12647906d23781fd23b63e4e747a3bf3b93a9fe0f630b82bf9bc"),
    ("tokenizer.json", 19990378, "40e444c744512f423da4c8443c47c21e22ff76056ba4e9796a81c04c13a9daf0"),
    ("tokenizer_config.json", 1129, "1fc5c245a8105b366e6bb103d448e462fda0e1177405f02678aa0c7b3f1dbeb3"),
    ("video_preprocessor_config.json", 385, "7768af27c1fafa9cc9011c1dc20067e03f8915e03b63504550e11d5066986d13"),
]

PRESETS: list[dict] = [
    {
        "id": "localmt_1_8b_q4",
        "group": "localmt",
        "name": "本地翻译 · Hy-MT3-1.8B（低显存推荐）",
        "short_name": "Hy-MT3-1.8B-Q4_K_M",
        "tagline": "约 1.35 GB 下载 · 估算推理约 2.5 GB 显存 · 约需空闲 3 GB（估算值）",
        "recommended": True,
        "repo": "tencent/Hy-MT3-1.8B-GGUF",
        "revision": "02969629feae5b30a9c084179517a5de188f8862",
        "license": "Apache-2.0",
        "license_url": "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF",
        "target_subdir": "",
        "min_free_vram_gb": 3.0,
        "min_bytes": 1 << 30,
        "files": [
            {"name": "Hy-MT3-1.8B-Q4_K_M.gguf", "size": 1348432160,
             "sha256": "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942"},
        ],
        "note": "低显存档。3.0 GB 阈值为估算参考值，可在下方手动微调或设为 0 跳过预检。",
    },
    {
        "id": "localmt_7b_q4",
        "group": "localmt",
        "name": "本地翻译 · Hy-MT3-7B（质量档 / 原默认）",
        "short_name": "Hy-MT3-7B-Q4_K_M",
        "tagline": "约 5.15 GB 下载 · 实测约 5.6 GB 显存 · 约需空闲 5.8 GB（实测值）",
        "recommended": False,
        "repo": "tencent/Hy-MT3-7B-GGUF",
        "revision": "4447cb3fa166b0a9b7219fe942a7fa979ac46423",
        "license": "Apache-2.0",
        "license_url": "https://huggingface.co/tencent/Hy-MT3-7B-GGUF",
        "target_subdir": "",
        "min_free_vram_gb": 5.8,
        "min_bytes": 1 << 30,
        "files": [
            {"name": "Hy-MT3-7B-Q4_K_M.gguf", "size": 5145531232,
             "sha256": "e08a5098918c6615e1a84fbe714637237bfdc832e17761bdde4bb65878eb17c9"},
        ],
        "note": "翻译质量更稳，但 8 GB 显卡加载它时建议先卸载出图模型。",
    },
    {
        "id": "recaption_q4",
        "group": "recaption",
        "name": "本地重描述 · ToriiGate Q4_K_L（低显存档）",
        "short_name": "ToriiGate Q4_K_L",
        "tagline": "约 3.90 GB 下载（模型 + Q8 mmproj）· 比 Q5 省约 0.6 GB 显存",
        "recommended": True,
        "repo": "SleepVeryHard/ToriiGate-0.5_GGUF",
        "revision": "a5ff25de09b4dc20ba16d4248e768ac42961506d",
        "license": "MIT（第三方量化仓）",
        "license_url": "https://huggingface.co/SleepVeryHard/ToriiGate-0.5_GGUF",
        "target_subdir": "",
        "min_free_vram_gb": None,
        "min_bytes": 256 << 20,
        "files": [
            {"name": "ToriiGate-0.5_Q4_K_L.gguf", "size": 3538190272,
             "sha256": "49c1d8d597d8e5b9a8c50880aa1807c100103ccdcead1874b57e8580a586c094"},
            {"name": "mmproj_Q8_0.gguf", "size": 366894624,
             "sha256": "a562aa2dfb0daf2b92eeeb665dc95d55fc9bb1d45efa062c7941d61df5ec928e"},
        ],
        "note": "模型与视觉投影必须成对使用；下载后会作为一组路径应用。",
    },
    {
        "id": "recaption_q5",
        "group": "recaption",
        "name": "本地重描述 · ToriiGate Q5_K_L（原默认）",
        "short_name": "ToriiGate Q5_K_L",
        "tagline": "约 4.58 GB 下载（模型 + BF16 mmproj）· 推理约需 4.6 GB 显存",
        "recommended": False,
        "repo": "SleepVeryHard/ToriiGate-0.5_GGUF",
        "revision": "a5ff25de09b4dc20ba16d4248e768ac42961506d",
        "license": "MIT（第三方量化仓）",
        "license_url": "https://huggingface.co/SleepVeryHard/ToriiGate-0.5_GGUF",
        "target_subdir": "",
        "min_free_vram_gb": None,
        "min_bytes": 256 << 20,
        "files": [
            {"name": "ToriiGate-0.5_Q5_K_L.gguf", "size": 3904372672,
             "sha256": "0e0283e454b3938641cda3b56d4a6f3bd7dc4aee61276a815f6df3e2b256f4a0"},
            {"name": "mmproj_BF16.gguf", "size": 675569184,
             "sha256": "69ba75f8fbb161395ba8a2aef9c0784eb055415575499f88f95a46e55b78128f"},
        ],
        "note": "与原默认文件名完全一致，下载到默认位置即可直接重描述。",
    },
    {
        "id": "similarity",
        "group": "similarity",
        "name": "图像相似度 · WeMM-Embedding-Omni-0.9B",
        "short_name": "WeMM 0.9B（23 个必需文件）",
        "tagline": "约 1.94 GB 下载 · BF16 权重 · 还需配置独立 Python 环境（不支持自定义模型）",
        "recommended": False,
        "repo": "tencent/WeMM-Embedding-Omni-0.9B",
        "revision": "027287f57de3d701f73361bfd35a141c997ebd81",
        "license": "Apache-2.0",
        "license_url": "https://huggingface.co/tencent/WeMM-Embedding-Omni-0.9B",
        "target_subdir": "WeMM-Embedding-Omni-0.9B",
        "min_free_vram_gb": None,
        "min_bytes": 512 << 20,
        "files": [
            {"name": name, "size": size, "sha256": sha}
            for name, size, sha in _WEMM_FILES
        ],
        "note": "23 个运行必需文件全部校验通过后才整套就位；排除 assets/ 与示例脚本。",
    },
]

_BY_ID = {p["id"]: p for p in PRESETS}


def get_preset(item_id: str) -> dict | None:
    p = _BY_ID.get(str(item_id or ""))
    return dict(p) if p else None


def all_presets() -> list[dict]:
    return [dict(p) for p in PRESETS]


def total_bytes(preset: dict) -> int:
    return sum(int(f["size"]) for f in preset["files"])


def localmt_min_bytes_for(path: str) -> int:
    """按当前本地翻译路径决定环境检查的体积下限（字节）。"""
    base = os.path.basename(str(path or "")).lower()
    for p in PRESETS:
        if p["group"] == "localmt":
            first = p["files"][0]["name"].lower()
            if base == first:
                return int(p["min_bytes"])
    return 512 << 20  # 自定义 GGUF 统一 512 MiB 下限，避免小模型误报
