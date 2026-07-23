"""Phase 2 文件系统工具 —— Agent 的"手"，用来操作本地文件。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读
══════════════════════════════════════════════════════════════════════

这 8 个工具让 Agent 能够操作你电脑上的文件。每个工具在操作前
都会通过 Sandbox（安全沙箱）校验路径，确保 Agent 只能在
白名单目录内活动。

工具清单:
  ★ list_files        — 列出目录内容
  ★ search_files      — 按文件名/内容搜索
  ★ read_file         — 读取文件内容（含智能路由 M-04 🆕）
  ★ write_file        — 创建/覆盖文件
  ★ move_file         — 移动/重命名文件
  ★ delete_file       — 删除文件或空目录
  ★ create_directory  — 创建目录（支持递归）   🆕
  ★ delete_directory  — 删除目录（多层安全锁） 🆕

安全设计:
  每个工具的第一步都是 sandbox.validate(path, write=...)
  → 路径在白名单内？✅ 放行
  → 路径在白名单外？⛔ 拦截，返回拒绝原因

══════════════════════════════════════════════════════════════════════
v0.4.0 智能路由 (2026-07-20) — SRS M-04
══════════════════════════════════════════════════════════════════════

  1. 🔧 read_file M-04 智能路由:
       - 图片 → 自动委托 inspect_image (颜色分析 + 色系分布)
       - PDF  → 自动委托 read_pdf (文本提取 + 表格识别)
       - Office 文档 → 自动委托 read_document (Word/Excel/PPT 解析)
       - 降级: 依赖缺失时提示安装命令，不阻断

══════════════════════════════════════════════════════════════════════
v0.2.0 优化 (2026-07-20)
══════════════════════════════════════════════════════════════════════

  1. 🆕 create_directory  — 支持递归创建目录
  2. 🆕 delete_directory  — 带安全锁的目录删除
  3. 🔧 read_file 智能降级:
       - 路径是目录 → 自动列出内容并引导用户
       - 路径不存在 → 模糊匹配候选
       - 二进制文件 → 返回元信息 (图片/视频/压缩包)
  4. 🔧 search_files 增加内容搜索 (search_content=True)
  5. 🔧 delete_file 支持删除空目录
"""

from __future__ import annotations

import difflib
import mimetypes
import os
import shutil
import struct
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# 导入沙箱——所有工具的第一步都是调用它
from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════════════════════════

# 文本文件扩展名（可直接读取内容）
_TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".json", ".log", ".csv", ".html", ".htm",
    ".css", ".js", ".yaml", ".yml", ".toml", ".xml", ".ini", ".cfg",
    ".env", ".sh", ".bat", ".ps1", ".sql", ".r", ".rb", ".go", ".rs",
    ".ts", ".tsx", ".jsx", ".vue", ".svelte", ".c", ".cpp", ".h",
    ".hpp", ".java", ".kt", ".swift", ".scala", ".lua", ".php",
    ".tex", ".rst", ".org", ".conf", ".mk", ".cmake", ".dockerfile",
}

# 图片扩展名
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".ico", ".tiff", ".tif"}

# 视频扩展名
_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg"}

# 音频扩展名
_AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".flac", ".ogg", ".wma", ".m4a", ".opus", ".wav"}

# 压缩包扩展名
_ARCHIVE_EXTENSIONS = {".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz", ".tgz", ".tbz2"}

# 文档扩展名
_DOC_EXTENSIONS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp"}


def _categorize_file(filepath: Path) -> Dict[str, str]:
    """识别文件类型并返回分类信息。

    返回字典包含:
        category: text | image | video | audio | archive | document | binary
        mime:     MIME 类型 (如 "image/png")
        label:    中文标签 (如 "PNG 图片")
    """
    ext = filepath.suffix.lower()
    mime, _ = mimetypes.guess_type(str(filepath))

    if ext in _TEXT_EXTENSIONS:
        return {"category": "text", "mime": mime or "text/plain", "label": "文本文件"}
    elif ext in _IMAGE_EXTENSIONS:
        return {"category": "image", "mime": mime or "image/unknown", "label": f"{ext[1:].upper()} 图片"}
    elif ext in _VIDEO_EXTENSIONS:
        return {"category": "video", "mime": mime or "video/unknown", "label": f"{ext[1:].upper()} 视频"}
    elif ext in _AUDIO_EXTENSIONS:
        return {"category": "audio", "mime": mime or "audio/unknown", "label": f"{ext[1:].upper()} 音频"}
    elif ext in _ARCHIVE_EXTENSIONS:
        return {"category": "archive", "mime": mime or "application/zip", "label": f"{ext[1:].upper()} 压缩包"}
    elif ext in _DOC_EXTENSIONS:
        return {"category": "document", "mime": mime or "application/octet-stream", "label": f"{ext[1:].upper()} 文档"}
    else:
        return {"category": "binary", "mime": mime or "application/octet-stream", "label": "二进制文件"}


def _get_image_dimensions(filepath: Path) -> Optional[Tuple[int, int]]:
    """尝试从文件头解析图片尺寸，不依赖 PIL。

    支持: JPEG, PNG, GIF, BMP, WebP
    返回: (width, height) 或 None
    """
    try:
        with open(filepath, "rb") as f:
            header = f.read(32)

        ext = filepath.suffix.lower()

        if ext in (".jpg", ".jpeg"):
            # JPEG: 搜索 SOF0 marker (0xFF 0xC0)
            f.seek(0)
            data = f.read(1)
            while data:
                if data == b"\xff":
                    marker = f.read(1)
                    if marker and marker[0] == 0xC0:  # SOF0
                        f.read(3)  # skip length + precision
                        height = struct.unpack(">H", f.read(2))[0]
                        width = struct.unpack(">H", f.read(2))[0]
                        return (width, height)
                    elif marker and 0xC0 <= marker[0] <= 0xCF:  # any SOF
                        f.read(3)
                        height = struct.unpack(">H", f.read(2))[0]
                        width = struct.unpack(">H", f.read(2))[0]
                        return (width, height)
                data = f.read(1)
            return None

        elif ext == ".png":
            # PNG: bytes 16-23 contain width and height
            if header[:8] == b"\x89PNG\r\n\x1a\n":
                width = struct.unpack(">I", header[16:20])[0]
                height = struct.unpack(">I", header[20:24])[0]
                return (width, height)
            return None

        elif ext == ".gif":
            # GIF: bytes 6-9 contain width and height (little-endian)
            if header[:6] in (b"GIF89a", b"GIF87a"):
                width = struct.unpack("<H", header[6:8])[0]
                height = struct.unpack("<H", header[8:10])[0]
                return (width, height)
            return None

        elif ext == ".bmp":
            # BMP: bytes 18-25 contain width and height
            if header[:2] == b"BM":
                width = struct.unpack("<I", header[18:22])[0]
                height = struct.unpack("<I", header[22:26])[0]
                return (width, height)
            return None

        elif ext == ".webp":
            # WebP: check RIFF header, dimensions depend on chunk type
            if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
                # VP8 chunk starts at byte 12
                chunk_header = header[12:16]
                if chunk_header == b"VP8 ":
                    # VP8 lossy: width/height at offset 26 (14 bytes into VP8 payload)
                    f.seek(26)
                    dims = struct.unpack("<HH", f.read(4))
                    return (dims[0] & 0x3FFF, dims[1] & 0x3FFF)
                elif chunk_header == b"VP8L":
                    # VP8L lossless: 4 bytes at offset 21
                    dims = struct.unpack("<I", header[21:25])[0]
                    return (1 + (dims & 0x3FFF), 1 + ((dims >> 14) & 0x3FFF))
                elif chunk_header == b"VP8X":
                    # VP8X extended: 3 bytes each for width+1 and height+1
                    dims = struct.unpack("<I", header[24:28])[0]
                    return ((dims & 0xFFFFFF) + 1, ((dims >> 24) & 0xFFFFFF) + 1)
            return None

        return None
    except Exception:
        return None


def _list_archive_contents(filepath: Path) -> Optional[str]:
    """尝试列出压缩包内容，支持 zip 和 tar。"""
    ext = filepath.suffix.lower()

    try:
        if ext == ".zip":
            with zipfile.ZipFile(filepath, "r") as zf:
                items = []
                for info in zf.infolist():
                    marker = "📁" if info.is_dir() else "📄"
                    size_str = ""
                    if not info.is_dir():
                        if info.file_size < 1024:
                            size_str = f" ({info.file_size} B)"
                        elif info.file_size < 1024 * 1024:
                            size_str = f" ({info.file_size / 1024:.1f} KB)"
                        else:
                            size_str = f" ({info.file_size / 1024 / 1024:.1f} MB)"
                    items.append(f"    {marker} {info.filename}{size_str}")
                return "\n".join(items[:50]) + (
                    f"\n    ... 还有 {len(items) - 50} 个条目" if len(items) > 50 else ""
                )
        elif ext in (".tar", ".gz", ".bz2", ".xz", ".tgz", ".tbz2"):
            import tarfile
            with tarfile.open(filepath, "r") as tf:
                items = []
                for info in tf.getmembers():
                    marker = "📁" if info.isdir() else "📄"
                    size_str = ""
                    if not info.isdir():
                        if info.size < 1024:
                            size_str = f" ({info.size} B)"
                        elif info.size < 1024 * 1024:
                            size_str = f" ({info.size / 1024:.1f} KB)"
                        else:
                            size_str = f" ({info.size / 1024 / 1024:.1f} MB)"
                    items.append(f"    {marker} {info.name}{size_str}")
                return "\n".join(items[:50]) + (
                    f"\n    ... 还有 {len(items) - 50} 个条目" if len(items) > 50 else ""
                )
    except Exception as exc:
        return f"    (无法读取包内容: {exc})"

    return None


def _format_size(size_bytes: int) -> str:
    """格式化文件大小为人类可读字符串。"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / 1024 / 1024:.1f} MB"


def _fuzzy_match(name: str, directory: Path, limit: int = 5) -> List[Path]:
    """在目录中模糊搜索匹配 name 的文件/子目录。

    匹配策略:
      1. 完全匹配 → 直接返回
      2. 包含匹配 (name in filename)
      3. difflib 近似匹配 (相似度 > 0.5)

    返回最多 limit 个匹配项。
    """
    name_lower = name.lower().strip()

    # 收集目录中的所有条目
    try:
        entries = sorted(directory.iterdir())
    except (PermissionError, OSError):
        return []

    # 策略 1: 完全匹配
    exact = [e for e in entries if e.name.lower() == name_lower]
    if exact:
        return exact[:limit]

    # 策略 2: 包含匹配
    contains = [e for e in entries if name_lower in e.name.lower()]
    if contains:
        return contains[:limit]

    # 策略 3: difflib 近似匹配
    names = [e.name for e in entries]
    close = difflib.get_close_matches(name, names, n=limit, cutoff=0.5)
    if close:
        return [directory / n for n in close]

    return []


def _list_directory_tree(target: Path, max_items: int = 50) -> str:
    """生成目录内容的格式化列表，标注每个条目的文件类型。

    对于混合内容目录（含子目录/文本/图片/视频等），
    每个条目都会显示其类型标签和大小。
    """
    try:
        items = sorted(target.iterdir())
    except (PermissionError, OSError) as exc:
        return f"    ⚠️ 无法读取目录内容: {exc}"

    if not items:
        return "    (空目录)"

    lines = []
    dir_count = 0
    file_count = 0
    total_size = 0

    for item in items:
        total_size += item.stat().st_size if not item.is_dir() else 0

        if item.is_dir():
            dir_count += 1
            # 统计子目录的文件数量
            try:
                sub_count = sum(1 for _ in item.iterdir())
                lines.append(f"  📁 {item.name}/ ({sub_count} 个项目)")
            except (PermissionError, OSError):
                lines.append(f"  📁 {item.name}/")
        else:
            file_count += 1
            info = _categorize_file(item)
            cat = info["category"]
            size_str = _format_size(item.stat().st_size)

            if cat == "text":
                lines.append(f"  📄 {item.name} ({size_str})")
            elif cat == "image":
                dims = _get_image_dimensions(item)
                if dims:
                    lines.append(f"  🖼️  {item.name} ({dims[0]}×{dims[1]}, {size_str})")
                else:
                    lines.append(f"  🖼️  {item.name} ({info['label']}, {size_str})")
            elif cat == "video":
                lines.append(f"  🎬 {item.name} ({info['label']}, {size_str})")
            elif cat == "audio":
                lines.append(f"  🎵 {item.name} ({info['label']}, {size_str})")
            elif cat == "archive":
                lines.append(f"  📦 {item.name} ({info['label']}, {size_str})")
            elif cat == "document":
                lines.append(f"  📑 {item.name} ({info['label']}, {size_str})")
            else:
                lines.append(f"  📄 {item.name} ({size_str})")

    summary = f"📂 {target}/ ({dir_count} 个目录, {file_count} 个文件, {_format_size(total_size)})"
    return summary + "\n" + "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════
# 工具 1：列出目录内容
# ═══════════════════════════════════════════════════════════════════

def list_files(directory: str = ".") -> str:
    """列出指定目录下的所有文件和子目录。

    触发场景:
      - "帮我看看 workspace 里有什么文件"
      - "列出 downloads 目录的内容"
      - "当前目录下有哪些文件？"

    参数:
        directory: 目录路径。默认为 "."（workspace 根目录）。
                   可以是相对路径，如 "downloads"。

    返回:
        目录内容列表，每个条目标注类型、大小。图片还显示分辨率。
        空目录会显示 "(空目录)"。
    """
    sandbox = get_sandbox()

    # 第 1 步：安全校验（只读操作，write=False）
    ok, msg = sandbox.validate(directory, write=False)
    if not ok:
        return msg

    target = Path(msg)

    # 第 2 步：检查路径是否存在
    if not target.exists():
        # 模糊匹配
        parent = target.parent if target.parent != target else Path(sandbox.allowed_dirs[0])
        candidates = _fuzzy_match(target.name, parent)
        if candidates:
            lines = [f"⚠️  目录不存在: {target}"]
            lines.append(f"\n💡 你是不是想找:")
            for c in candidates:
                marker = "📁" if c.is_dir() else "📄"
                lines.append(f"    {marker} {c.name}")
            return "\n".join(lines)
        return f"⚠️  目录不存在: {target}"

    if not target.is_dir():
        return f"⚠️  '{target}' 不是目录，请使用 read_file 读取文件内容"

    # 第 3 步：生成目录树
    return _list_directory_tree(target)


# ═══════════════════════════════════════════════════════════════════
# 工具 2：搜索文件
# ═══════════════════════════════════════════════════════════════════

def search_files(
    directory: str,
    pattern: str,
    search_content: bool = False,
    file_extensions: str = "*",
) -> str:
    """在指定目录中搜索匹配的文件名或文件内容。

    触发场景:
      - "帮我找一下所有 .py 文件"
      - "workspace 里有没有叫 config 的文件？"
      - "搜索包含 'TODO' 的文件"          ← 自动触发 content search
      - "找一下内容里有'API_KEY'的文件"    ← 自动触发 content search

    参数:
        directory:       要搜索的目录路径
        pattern:         搜索关键词（不区分大小写）。
                         例如 "py" 会匹配 "main.py"、"copy.txt" 等。
        search_content:  是否搜索文件内容（默认 False，只搜文件名）。
                         设为 True 时，会在文本文件内容中 grep 关键词。
        file_extensions: 限定搜索的文件扩展名，如 ".md,.py,.txt"。
                         "*" 表示不限（默认）。

    返回:
        匹配的文件路径列表。没有匹配时显示 "未找到"。
        搜索范围包含子目录。

    性能保护:
        - 跳过二进制文件
        - 跳过大于 1MB 的文件
        - 最多返回 50 条匹配
    """
    sandbox = get_sandbox()

    # 安全校验
    ok, msg = sandbox.validate(directory, write=False)
    if not ok:
        return msg

    target = Path(msg)
    if not target.exists() or not target.is_dir():
        # 模糊匹配
        parent = target.parent if target.parent != target else Path(sandbox.allowed_dirs[0])
        candidates = _fuzzy_match(target.name, parent)
        if candidates:
            lines = [f"⚠️  目录不存在: {target}"]
            lines.append(f"\n💡 你是不是想找:")
            for c in candidates:
                marker = "📁" if c.is_dir() else "📄"
                lines.append(f"    {marker} {c.name}")
            return "\n".join(lines)
        return f"⚠️  目录不存在: {target}"

    # 解析文件扩展名过滤
    allowed_exts: Optional[set] = None
    if file_extensions != "*":
        allowed_exts = {
            ext.strip().lower() if ext.strip().startswith(".") else f".{ext.strip().lower()}"
            for ext in file_extensions.split(",")
            if ext.strip()
        }

    # 文件名搜索 (原逻辑)
    if not search_content:
        pattern_lower = pattern.lower()
        matches: List[str] = []
        for item in sorted(target.rglob("*")):
            # 扩展名过滤
            if allowed_exts and item.suffix.lower() not in allowed_exts:
                continue
            if pattern_lower in item.name.lower():
                try:
                    rel_path = item.relative_to(target)
                except ValueError:
                    rel_path = item
                marker = "📁" if item.is_dir() else "📄"
                size_info = ""
                if not item.is_dir():
                    size_info = f" ({_format_size(item.stat().st_size)})"
                matches.append(f"  {marker} {rel_path}{size_info}")

        if not matches:
            return f"🔍 在 '{target}' 中未找到文件名包含 '{pattern}' 的文件"

        return f"🔍 搜索结果 ({len(matches)} 个匹配):\n" + "\n".join(matches[:50]) + (
            f"\n  ... 还有 {len(matches) - 50} 个结果" if len(matches) > 50 else ""
        )

    # 内容搜索 (新功能)
    pattern_lower = pattern.lower()
    content_matches: List[str] = []
    max_file_size = 1 * 1024 * 1024  # 1MB

    for item in sorted(target.rglob("*")):
        if not item.is_file():
            continue

        # 扩展名过滤
        if allowed_exts and item.suffix.lower() not in allowed_exts:
            continue

        # 跳过二进制和非文本文件
        if item.suffix.lower() not in _TEXT_EXTENSIONS:
            continue

        # 跳过过大文件
        if item.stat().st_size > max_file_size:
            continue

        try:
            content = item.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        if pattern_lower in content.lower():
            try:
                rel_path = item.relative_to(target)
            except ValueError:
                rel_path = item

            # 找到匹配行（最多 3 行预览）
            lines = content.splitlines()
            matched_lines = [
                (i + 1, line.strip()[:120])
                for i, line in enumerate(lines)
                if pattern_lower in line.lower()
            ]

            content_matches.append((rel_path, item.stat().st_size, matched_lines))

    if not content_matches:
        return f"🔍 在 '{target}' 中未找到内容包含 '{pattern}' 的文件"

    result_lines = [f"🔍 内容搜索 '{pattern}' ({len(content_matches)} 个文件):"]
    for rel_path, size, ml in content_matches[:30]:
        result_lines.append(f"  📄 {rel_path} ({_format_size(size)})")
        for line_no, line_text in ml[:3]:
            result_lines.append(f"      L{line_no}: {line_text}")
        if len(ml) > 3:
            result_lines.append(f"      ... 还有 {len(ml) - 3} 处匹配")

    if len(content_matches) > 30:
        result_lines.append(f"  ... 还有 {len(content_matches) - 30} 个文件")

    return "\n".join(result_lines)


# ═══════════════════════════════════════════════════════════════════
# 工具 3：读取文件内容（智能降级版）
# ═══════════════════════════════════════════════════════════════════

def read_file(path: str) -> str:
    """读取文件内容。如果是目录则列出目录树，如果是媒体文件则返回元信息。

    触发场景:
      - "帮我看看 config.json 里写了什么"
      - "读取 readme.txt 的内容"
      - "打开 main.py"
      - "帮我看一下 小p卢浮宫 文件夹里有什么"      ← 目录 → 自动列出
      - "读取一下这张图片的信息"                      ← 图片 → 返回元信息

    参数:
        path: 文件或目录路径

    返回:
        - 文本文件 → 文件内容
        - 目录 → 目录内容概览 + 引导用户指定具体文件
        - 图片 → 分辨率/格式/大小
        - 视频/音频 → 格式/大小
        - 压缩包 → 包内文件清单
        - 路径不存在 → 模糊匹配候选

    限制:
        - 文本文件最大 500KB（防止 LLM 上下文溢出）
        - 其他文件返回元信息，不读取内容
    """
    sandbox = get_sandbox()

    # 安全校验
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    filepath = Path(msg)

    # ═════════════════════════════════════════════════════════════
    # 情况 1：路径不存在 → 模糊匹配
    # ═════════════════════════════════════════════════════════════
    if not filepath.exists():
        # 尝试模糊匹配
        parent = filepath.parent if filepath.parent != filepath else Path(sandbox.allowed_dirs[0])
        candidates = _fuzzy_match(filepath.name, parent)
        if candidates:
            lines = [f"⚠️  文件/目录不存在: {filepath.name}"]
            lines.append(f"\n💡 你是不是想找:")
            for c in candidates:
                if c.is_dir():
                    lines.append(f"    📁 {c.name}/ (文件夹)")
                else:
                    info = _categorize_file(c)
                    lines.append(f"    📄 {c.name} ({info['label']})")
            lines.append(f"\n请确认具体路径，或者我可以帮你列出当前目录的所有内容。")
            return "\n".join(lines)
        return (
            f"⚠️  文件/目录不存在: {filepath}\n"
            f"💡 提示: 可以用 search_files 在当前目录搜索，或确认路径是否正确。"
        )

    # ═════════════════════════════════════════════════════════════
    # 情况 2：路径是目录 → 列出目录树 + 引导
    # ═════════════════════════════════════════════════════════════
    if filepath.is_dir():
        tree = _list_directory_tree(filepath)

        # 检查目录内容类型构成
        try:
            items = list(filepath.iterdir())
        except (PermissionError, OSError):
            items = []

        text_files = [i for i in items if i.is_file() and i.suffix.lower() in _TEXT_EXTENSIONS]
        media_files = [i for i in items if i.is_file() and _categorize_file(i)["category"] != "text"]

        lines = [
            f"{tree}",
            "",
            "💡 你想读取哪个文件？例如:",
        ]
        if text_files:
            for tf in text_files[:3]:
                lines.append(f"    read_file(\"{filepath.name}/{tf.name}\")")
        if not text_files and media_files:
            lines.append(f"    (该目录只有媒体/二进制文件，无法直接读取文本内容)")
        if not items:
            lines.append(f"    (该目录为空)")

        return "\n".join(lines)

    # ═════════════════════════════════════════════════════════════
    # 情况 3：文件 → 按类型分别处理
    # ═════════════════════════════════════════════════════════════
    file_info = _categorize_file(filepath)
    cat = file_info["category"]
    size = filepath.stat().st_size
    size_str = _format_size(size)

    # ── 3a. 文本文件 → 直接读取 ────────────────────────────────
    if cat == "text":
        max_size = 500 * 1024  # 500KB
        if size > max_size:
            # 太大了，只返回前 500 行
            try:
                with open(filepath, "r", encoding="utf-8", errors="replace") as f:
                    lines_list = []
                    for i, line in enumerate(f):
                        if i >= 500:
                            break
                        lines_list.append(line.rstrip("\n"))
                preview = "\n".join(lines_list)
                return (
                    f"📄 {filepath}\n"
                    f"   类型: 文本文件 | 大小: {size_str}\n"
                    f"   ⚠️  文件过大（限制: 500KB），仅显示前 500 行:\n"
                    f"{'─' * 60}\n"
                    f"{preview}\n"
                    f"{'─' * 60}\n"
                    f"💡 建议用 search_files 搜索特定内容，或用编辑器打开完整文件。"
                )
            except Exception as exc:
                return f"⚠️  读取失败: {exc}"

        try:
            content = filepath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return f"⚠️  无法读取 '{filepath}': 文件编码不是 UTF-8，可能是二进制文件"
        except Exception as exc:
            return f"⚠️  读取失败: {exc}"

        return f"📄 {filepath} ({size_str})\n{'─' * 60}\n{content}\n{'─' * 60}"

    # ── 3b. 图片 → 智能路由到 inspect_image (M-04) ────────────
    if cat == "image":
        try:
            from src.tools.media import inspect_image
            return inspect_image(path)
        except ImportError:
            # 降级: Pillow 未安装时返回基础元信息
            dims = _get_image_dimensions(filepath)
            lines = [
                f"🖼️  {filepath}",
                f"   类型: {file_info['label']}",
                f"   大小: {size_str}",
            ]
            if dims:
                lines.append(f"   分辨率: {dims[0]} × {dims[1]} px")
            lines.append("")
            lines.append("💡 Pillow 未安装，仅显示元信息。安装: pip install Pillow")
            lines.append("   安装后可自动分析颜色分布。")
            return "\n".join(lines)

    # ── 3c. 视频 → 元信息 ──────────────────────────────────────
    if cat == "video":
        return (
            f"🎬 {filepath}\n"
            f"   类型: {file_info['label']}\n"
            f"   大小: {size_str}\n"
            f"\n"
            f"💡 这是视频文件，无法直接读取内容。\n"
            f"   如需播放，请用视频播放器打开。\n"
            f"   如需删除、移动或重命名此文件，请直接告诉我。"
        )

    # ── 3d. 音频 → 元信息 ──────────────────────────────────────
    if cat == "audio":
        return (
            f"🎵 {filepath}\n"
            f"   类型: {file_info['label']}\n"
            f"   大小: {size_str}\n"
            f"\n"
            f"💡 这是音频文件，无法直接读取内容。\n"
            f"   如需播放，请用音频播放器打开。"
        )

    # ── 3e. 压缩包 → 列出内容 ──────────────────────────────────
    if cat == "archive":
        contents = _list_archive_contents(filepath)
        lines = [
            f"📦 {filepath}",
            f"   类型: {file_info['label']}",
            f"   大小: {size_str}",
        ]
        if contents:
            lines.append(f"\n📋 包内文件清单:")
            lines.append(contents)
        else:
            lines.append(f"\n   (暂不支持解析此压缩格式的内部内容)")

        lines.append("")
        lines.append("💡 这是压缩包，无法直接查看内容。")
        lines.append("   如需解压或删除此文件，请告诉我。")
        return "\n".join(lines)

    # ── 3f. 文档（PDF/Word/Excel 等）→ 智能路由 (M-04) ──────
    if cat == "document":
        ext = filepath.suffix.lower()
        try:
            from src.tools.media import read_pdf, read_document
            if ext == ".pdf":
                return read_pdf(path)
            elif ext in (".docx", ".xlsx", ".xls", ".pptx"):
                return read_document(path)
            else:
                # 其他文档格式（.doc, .odt 等）暂不支持深度解析
                return (
                    f"📑 {filepath}\n"
                    f"   类型: {file_info['label']}\n"
                    f"   大小: {size_str}\n"
                    f"\n"
                    f"💡 此文档格式暂不支持内容解析。\n"
                    f"   支持的格式: PDF, Word (.docx), Excel (.xlsx), PPT (.pptx)\n"
                    f"   如需查看，请用相应的办公软件打开，或使用 open_file 工具。"
                )
        except ImportError:
            return (
                f"📑 {filepath}\n"
                f"   类型: {file_info['label']}\n"
                f"   大小: {size_str}\n"
                f"\n"
                f"💡 文档解析库未安装，仅显示元信息。\n"
                f"   安装: pip install pdfplumber python-docx openpyxl\n"
                f"   安装后可自动提取文档文本内容。"
            )

    # ── 3g. 未知二进制 → 元信息 ─────────────────────────────────
    return (
        f"📄 {filepath}\n"
        f"   类型: {file_info['label']} ({file_info['mime']})\n"
        f"   大小: {size_str}\n"
        f"\n"
        f"💡 这是二进制文件，无法直接读取为文本。\n"
        f"   建议用相应的专业软件打开。"
    )


# ═══════════════════════════════════════════════════════════════════
# 工具 4：创建/覆盖文件
# ═══════════════════════════════════════════════════════════════════

def write_file(path: str, content: str) -> str:
    """创建新文件或覆盖已有文件的内容。

    ⚠️  如果文件已存在，其内容将被覆盖！

    触发场景:
      - "帮我把这段话保存到 output/notes.txt"
      - "创建一个 config.json，内容是 {...}"
      - "更新 README.md"

    参数:
        path:    文件路径（要写入的位置）
        content: 要写入的内容（文本）

    返回:
        操作结果说明。
    """
    sandbox = get_sandbox()

    # 安全校验（写操作，write=True）
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    filepath = Path(msg)

    # 不允许写入目录（路径已存在且是目录的情况）
    if filepath.exists() and filepath.is_dir():
        return (
            f"⚠️  无法写入: '{filepath}' 是一个目录。\n"
            f"💡 如果你想在目录中创建文件，请指定完整文件路径。\n"
            f"   如: write_file(\"{path}/文件名.txt\", \"内容\")"
        )

    # 确保父目录存在
    filepath.parent.mkdir(parents=True, exist_ok=True)

    # 判断是新建还是覆盖
    is_new = not filepath.exists()

    # 写入文件
    try:
        filepath.write_text(content, encoding="utf-8")
    except Exception as exc:
        return f"⚠️  写入失败: {exc}"

    # 反馈信息
    action = "✅ 新建" if is_new else "✅ 覆盖"
    return f"{action}: {filepath} ({len(content)} 字符, {filepath.stat().st_size} 字节)"


# ═══════════════════════════════════════════════════════════════════
# 工具 5：移动/重命名文件
# ═══════════════════════════════════════════════════════════════════

def move_file(source: str, destination: str) -> str:
    """移动文件到新位置，或重命名文件。

    触发场景:
      - "把 temp.txt 移到 output 目录"
      - "帮我重命名 notes.txt 为 notes_backup.txt"
      - "把下载的文件整理到 downloads 子目录"

    参数:
        source:      源文件路径
        destination: 目标路径（可以是目录或文件路径）

    返回:
        操作结果说明。

    注意:
        - 如果目标路径是已有目录，文件会被移入该目录（保持原名）
        - 如果目标路径不存在，文件会被移动并重命名
        - 如果目标文件已存在，会提示警告
    """
    sandbox = get_sandbox()

    # 安全校验源和目标（写操作）
    ok_src, msg_src = sandbox.validate(source, write=True)
    if not ok_src:
        return f"源路径: {msg_src}"

    ok_dst, msg_dst = sandbox.validate(destination, write=True)
    if not ok_dst:
        return f"目标路径: {msg_dst}"

    src_path = Path(msg_src)
    dst_path = Path(msg_dst)

    # 检查源文件是否存在
    if not src_path.exists():
        return f"⚠️  源文件不存在: {src_path}"

    # 如果目标是目录，文件移入该目录、保持原名
    if dst_path.is_dir():
        dst_path = dst_path / src_path.name

    # 如果目标已存在，提醒
    if dst_path.exists():
        return (
            f"⚠️  目标位置已存在文件: {dst_path}\n"
            f"   请先删除目标文件或选择不同的目标路径。"
        )

    # 确保目标父目录存在
    dst_path.parent.mkdir(parents=True, exist_ok=True)

    # 执行移动
    try:
        shutil.move(str(src_path), str(dst_path))
    except Exception as exc:
        return f"⚠️  移动失败: {exc}"

    is_dir = src_path.is_dir()
    item_type = "目录" if is_dir else "文件"
    return f"✅ 已移动{item_type}: {src_path.name} → {dst_path}"


# ═══════════════════════════════════════════════════════════════════
# 工具 6：删除文件（增强版 — 同时支持空目录）
# ═══════════════════════════════════════════════════════════════════

def delete_file(path: str) -> str:
    """删除指定文件或空目录。

    ⚠️  此操作不可逆！

    触发场景:
      - "帮我把 temp.log 删掉"
      - "删除 workspace 里的临时文件"
      - "删除空的 temp 文件夹"

    参数:
        path: 要删除的文件路径

    返回:
        操作结果说明。

    安全设计:
        - 文件 → 直接删除，返回文件信息
        - 空目录 → 直接删除
        - 非空目录 → 拒绝直接删除，返回目录摘要 + 引导使用 delete_directory
        - 路径必须在白名单内
    """
    sandbox = get_sandbox()

    # 安全校验（写操作）
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    filepath = Path(msg)

    # 检查是否存在
    if not filepath.exists():
        return f"⚠️  文件不存在: {filepath}"

    # ── 目录处理 ──────────────────────────────────────────────
    if filepath.is_dir():
        try:
            items = list(filepath.iterdir())
        except (PermissionError, OSError) as exc:
            return f"⚠️  无法访问目录: {exc}"

        if items:
            # 非空目录 → 拒绝直接删除，引导使用 delete_directory
            dir_count = sum(1 for i in items if i.is_dir())
            file_count = sum(1 for i in items if i.is_file())
            total_size = sum(
                i.stat().st_size for i in items if i.is_file()
            )

            return (
                f"⚠️  安全拦截: '{filepath}' 是非空目录，不允许直接通过 delete_file 删除。\n"
                f"\n"
                f"   目录内容: {file_count} 个文件, {dir_count} 个子目录, 共 {_format_size(total_size)}\n"
                f"\n"
                f"💡 如果要删除此目录及其所有内容，请使用:\n"
                f"     delete_directory(\"{filepath.name}\", recursive=True)\n"
                f"   或直接告诉我\"递归删除 {filepath.name} 文件夹\"。"
            )

        # 空目录 → 允许删除
        try:
            filepath.rmdir()
        except Exception as exc:
            return f"⚠️  删除失败: {exc}"

        return f"🗑️  已删除空目录: {filepath.name}"

    # ── 文件处理 ──────────────────────────────────────────────
    size = filepath.stat().st_size
    name = filepath.name

    # 执行删除
    try:
        filepath.unlink()
    except Exception as exc:
        return f"⚠️  删除失败: {exc}"

    return f"🗑️  已删除: {name} ({_format_size(size)})"


# ═══════════════════════════════════════════════════════════════════
# 工具 7：创建目录 🆕
# ═══════════════════════════════════════════════════════════════════

def create_directory(path: str) -> str:
    """创建新目录（支持递归创建不存在的父目录）。

    触发场景:
      - "在 xxx 文件夹里新建一个 yyy 文件夹"
      - "创建 output/images 目录"
      - "建一个叫 backup 的文件夹"

    参数:
        path: 要创建的目录路径（相对或绝对）

    返回:
        操作结果说明。

    安全规则:
        - 路径必须在沙箱白名单内
        - 目录已存在 → 提示但不报错
        - 父目录不存在 → 自动递归创建
    """
    sandbox = get_sandbox()

    # 安全校验（写操作）
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    dirpath = Path(msg)

    # 如果路径已存在且是文件（非目录）
    if dirpath.exists() and not dirpath.is_dir():
        return (
            f"⚠️  无法创建目录: '{dirpath}' 已存在且是一个文件。\n"
            f"💡 请换一个目录名，或先删除/移动该文件。"
        )

    # 目录已存在 → 不报错，提示即可
    if dirpath.is_dir():
        return (
            f"📁 目录已存在: {dirpath}/\n"
            f"   (无需创建，该目录已可用)"
        )

    # 创建目录（递归创建父目录）
    try:
        dirpath.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return f"⚠️  创建目录失败: {exc}"

    # 确认创建成功
    created_dirs = [dirpath]
    # 回溯找出所有被创建的父目录
    p = dirpath.parent
    while p != Path(sandbox.allowed_dirs[0]).parent:
        try:
            if p.stat().st_ctime == dirpath.stat().st_ctime:
                created_dirs.append(p)
        except Exception:
            pass
        p = p.parent

    if len(created_dirs) > 1:
        return (
            f"✅ 已创建目录（含父目录）: {dirpath}/\n"
            f"   创建了 {len(created_dirs)} 层目录"
        )
    else:
        return f"✅ 已创建目录: {dirpath}/"


# ═══════════════════════════════════════════════════════════════════
# 工具 8：删除目录 🆕
# ═══════════════════════════════════════════════════════════════════

def delete_directory(path: str, recursive: bool = False) -> str:
    """删除目录。

    ⚠️  此操作不可逆！
    ⚠️  默认只能删除空目录。要删除非空目录，必须显式设置 recursive=True。

    触发场景:
      - "删除空的 temp 文件夹"
      - "把小p卢浮宫文件夹连同内容一起删掉"    ← recursive=True
      - "清理 output 目录"                       ← recursive=True

    参数:
        path:      要删除的目录路径
        recursive: 是否递归删除非空目录（默认 False）。
                   只有用户明确说 "递归删除" / "连同内容一起删" 时才设为 True。

    返回:
        操作结果说明。

    安全设计（多层防护）:
        ① 沙箱白名单校验
        ② 默认只删空目录
        ③ 非空目录 → 返回内容摘要 + 要求确认
        ④ recursive=True 需要用户明确表达意图
    """
    sandbox = get_sandbox()

    # 安全校验（写操作）
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    dirpath = Path(msg)

    # 检查是否存在
    if not dirpath.exists():
        return f"⚠️  目录不存在: {dirpath}"

    # 不是目录
    if not dirpath.is_dir():
        return (
            f"⚠️  '{dirpath}' 不是目录，是文件。\n"
            f"💡 请使用 delete_file(\"{dirpath.name}\") 来删除文件。"
        )

    # 统计目录内容
    try:
        all_items = list(dirpath.rglob("*"))
    except (PermissionError, OSError) as exc:
        return f"⚠️  无法访问目录: {exc}"

    file_count = sum(1 for i in all_items if i.is_file())
    dir_count = sum(1 for i in all_items if i.is_dir())
    total_size = sum(
        i.stat().st_size for i in all_items if i.is_file()
    )

    # ── 空目录 → 直接删除 ────────────────────────────────────
    if not all_items:
        try:
            dirpath.rmdir()
        except Exception as exc:
            return f"⚠️  删除失败: {exc}"
        return f"🗑️  已删除空目录: {dirpath.name}"

    # ── 非空目录 + recursive=False → 拦截 ────────────────────
    if not recursive:
        return (
            f"⚠️  目录非空，无法删除: {dirpath.name}/\n"
            f"\n"
            f"   目录内容: {file_count} 个文件, {dir_count} 个子目录, "
            f"共 {_format_size(total_size)}\n"
            f"\n"
            f"💡 如果确认要删除此目录及其所有内容，请明确告诉我:\n"
            f"     \"递归删除 {dirpath.name}\" 或 \"连同内容一起删掉 {dirpath.name}\"\n"
            f"   或者调用: delete_directory(\"{dirpath.name}\", recursive=True)"
        )

    # ── 非空目录 + recursive=True → 执行删除 ─────────────────
    # 生成删除前的内容摘要（用于二次确认）
    try:
        top_items = sorted(dirpath.iterdir())
        preview = []
        for item in top_items[:10]:
            marker = "📁" if item.is_dir() else "📄"
            preview.append(f"    {marker} {item.name}")
        if len(top_items) > 10:
            preview.append(f"    ... 还有 {len(top_items) - 10} 个顶层条目")
    except Exception:
        preview = ["    (无法列出内容)"]

    try:
        shutil.rmtree(str(dirpath))
    except Exception as exc:
        return f"⚠️  删除失败: {exc}"

    return (
        f"🗑️  已递归删除目录: {dirpath.name}/\n"
        f"   删除内容: {file_count} 个文件, {dir_count} 个子目录, "
        f"共 {_format_size(total_size)}\n"
        f"\n"
        f"📋 被删除的顶层条目:\n"
        + "\n".join(preview)
    )
