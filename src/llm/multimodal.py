"""多模态消息构建 — 将图片/文件编码为 API 可接受的格式。

══════════════════════════════════════════════════════════════════════
OpenAI Vision API 兼容格式（阿里云百炼 DashScope 也兼容此格式）

  文本消息:
    {"role": "user", "content": "你好"}

  多模态消息（文本 + 图片）:
    {"role": "user", "content": [
      {"type": "text", "text": "这张截图里有什么？"},
      {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBOR..."}}
    ]}

══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ── 支持的图片 MIME 类型 ────────────────────────────────────────
_IMAGE_MIME_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
}


def encode_image_to_base64(filepath: Path) -> Optional[Dict[str, Any]]:
    """将图片文件编码为 Base64，返回 API 所需格式。

    参数:
        filepath: 图片文件路径

    返回:
        {
          "base64": "iVBORw0KGgo...",
          "mime_type": "image/png",
          "width": 1920,
          "height": 1080,
          "file_size": "2.3 MB",
          "file_name": "screenshot.png",
          "data_uri": "data:image/png;base64,iVBOR..."
        }
        失败时返回 None
    """
    ext = filepath.suffix.lower()
    mime_type = _IMAGE_MIME_MAP.get(ext)
    if mime_type is None:
        return None

    try:
        raw_bytes = filepath.read_bytes()
    except (OSError, PermissionError):
        return None

    # 尝试获取尺寸（不依赖 PIL）
    width, height = _get_image_dims_fast(filepath)

    b64 = base64.b64encode(raw_bytes).decode("ascii")
    data_uri = f"data:{mime_type};base64,{b64}"

    size_bytes = len(raw_bytes)
    if size_bytes < 1024:
        size_str = f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        size_str = f"{size_bytes / 1024:.1f} KB"
    else:
        size_str = f"{size_bytes / 1024 / 1024:.1f} MB"

    return {
        "base64": b64,
        "mime_type": mime_type,
        "width": width,
        "height": height,
        "file_size": size_str,
        "file_name": filepath.name,
        "data_uri": data_uri,
    }


def build_multimodal_message(text: str, images: List[Dict[str, Any]]) -> Dict[str, Any]:
    """构建多模态消息（文本 + 图片）。

    参数:
        text:   文本提示词
        images: 图片信息列表，每项来自 encode_image_to_base64()

    返回:
        OpenAI Vision API 兼容的消息格式:
        {"role": "user", "content": [...]}
    """
    content: List[Dict[str, Any]] = [
        {"type": "text", "text": text},
    ]

    for img in images:
        content.append({
            "type": "image_url",
            "image_url": {"url": img["data_uri"]},
        })

    return {"role": "user", "content": content}


def is_multimodal_request(text: str, file_paths: Optional[List[str]] = None) -> bool:
    """判断是否为多模态请求（需要传图片给 LLM）。

    参数:
        text:       用户输入文本
        file_paths: 涉及的文件路径列表

    返回:
        True = 需要多模态处理
    """
    if not file_paths:
        return False

    for p in file_paths:
        ext = Path(p).suffix.lower()
        if ext in _IMAGE_MIME_MAP:
            return True

    return False


# ── 辅助: 快速获取图片尺寸（纯二进制头解析，不依赖 PIL） ────────

def _get_image_dims_fast(filepath: Path) -> Tuple[Optional[int], Optional[int]]:
    """从文件头解析图片尺寸。支持 JPEG/PNG/GIF/BMP/WebP。"""
    import struct
    ext = filepath.suffix.lower()
    try:
        with open(filepath, "rb") as f:
            hdr = f.read(32)
        if ext in (".jpg", ".jpeg"):
            f = open(filepath, "rb")
            d = f.read(1)
            while d:
                if d == b"\xff":
                    m = f.read(1)
                    if m and 0xC0 <= m[0] <= 0xCF:
                        f.read(3)
                        return (struct.unpack(">H", f.read(2))[0],
                                struct.unpack(">H", f.read(2))[0])
                d = f.read(1)
            f.close()
        elif ext == ".png" and hdr[:8] == b"\x89PNG\r\n\x1a\n":
            return (struct.unpack(">I", hdr[16:20])[0],
                    struct.unpack(">I", hdr[20:24])[0])
        elif ext == ".gif" and hdr[:6] in (b"GIF89a", b"GIF87a"):
            return (struct.unpack("<H", hdr[6:8])[0],
                    struct.unpack("<H", hdr[8:10])[0])
        elif ext == ".bmp" and hdr[:2] == b"BM":
            return (struct.unpack("<I", hdr[18:22])[0],
                    struct.unpack("<I", hdr[22:26])[0])
        elif ext == ".webp" and hdr[:4] == b"RIFF":
            ch = hdr[12:16]
            if ch == b"VP8 ":
                dd = struct.unpack("<HH", hdr[26:30])
                return (dd[0] & 0x3FFF, dd[1] & 0x3FFF)
            if ch == b"VP8L":
                d = struct.unpack("<I", hdr[21:25])[0]
                return (1 + (d & 0x3FFF), 1 + ((d >> 14) & 0x3FFF))
            if ch == b"VP8X":
                d = struct.unpack("<I", hdr[24:28])[0]
                return ((d & 0xFFFFFF) + 1, ((d >> 24) & 0xFFFFFF) + 1)
    except Exception:
        pass
    return (None, None)
