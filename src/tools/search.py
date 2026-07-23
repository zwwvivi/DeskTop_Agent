"""v0.5.0 语义搜索工具 — 基于 LLM 理解的文件内容搜索。

══════════════════════════════════════════════════════════════════════
v0.5.0 新增

当前 search_files 只能按文件名/关键词匹配。用户说"找出所有涉及
违约金的合同"时，关键词 "违约金" 搜不到用了 "罚则" 或 "赔偿条款"
的文件。

search_by_content 让 LLM 阅读每个文件的摘要，然后判断哪些文件匹配
用户的语义描述。这比关键词匹配准确得多。

工具清单:
  ★ search_by_content — LLM 语义搜索（按内容描述匹配文件）
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# 辅助: 文件类型分类（复用于 folder.py）
# ═══════════════════════════════════════════════════════════════════

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".tiff", ".tif"}
_DOC_EXTS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp"}
_TEXT_EXTS = {".txt", ".md", ".py", ".json", ".csv", ".html", ".css", ".js", ".yaml", ".yml",
              ".toml", ".xml", ".log", ".sh", ".sql", ".r", ".rb", ".go", ".rs", ".ts", ".tsx",
              ".c", ".cpp", ".h", ".java", ".kt", ".swift", ".conf", ".cfg", ".ini", ".env"}
_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz", ".tgz", ".tbz2"}
_VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg"}
_AUDIO_EXTS = {".mp3", ".wav", ".aac", ".flac", ".ogg", ".wma", ".m4a", ".opus"}


def _classify_file(suffix: str) -> str:
    s = suffix.lower()
    if s in _IMAGE_EXTS:
        return "图片"
    if s in _DOC_EXTS:
        return "文档"
    if s in _TEXT_EXTS:
        return "文本"
    if s in _ARCHIVE_EXTS:
        return "压缩包"
    if s in _VIDEO_EXTS:
        return "视频"
    if s in _AUDIO_EXTS:
        return "音频"
    return "其他"


def _fmt_size(b: int) -> str:
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b / 1024 / 1024:.1f} MB"


def _read_quick_summary(fp: Path, max_chars: int = 150) -> str:
    """快速读取文件摘要（不调用完整媒体工具，轻量版）。"""
    ext = fp.suffix.lower()
    cat = _classify_file(ext)

    if cat == "文本":
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
            return text.strip()[:max_chars].replace("\n", " ")
        except Exception:
            return f"{_fmt_size(fp.stat().st_size)} 文本文件"

    if cat == "文档":
        if ext == ".pdf":
            try:
                from src.tools.media import read_pdf
                result = read_pdf(str(fp), pages="1")
                # 提取第一段有效文本
                for line in result.splitlines():
                    stripped = line.strip()
                    if stripped and not stripped.startswith("📑") and not stripped.startswith("─") \
                       and not stripped.startswith(">") and len(stripped) > 20:
                        return stripped[:max_chars]
                return f"{_fmt_size(fp.stat().st_size)} PDF 文档"
            except Exception:
                return f"{_fmt_size(fp.stat().st_size)} PDF 文档"
        else:
            # Office 文档
            try:
                from src.tools.media import read_document
                result = read_document(str(fp))
                for line in result.splitlines():
                    stripped = line.strip()
                    if stripped and not stripped.startswith("📑") and not stripped.startswith("─") \
                       and not stripped.startswith("#") and not stripped.startswith(">") \
                       and len(stripped) > 20:
                        return stripped[:max_chars]
                return f"{_fmt_size(fp.stat().st_size)} 文档"
            except Exception:
                return f"{_fmt_size(fp.stat().st_size)} 文档"

    if cat == "图片":
        dims_str = ""
        try:
            import struct
            with open(fp, "rb") as f:
                hdr = f.read(32)
            if ext in (".jpg", ".jpeg") or ext == ".png" and hdr[:8] == b"\x89PNG\r\n\x1a\n":
                dims_str = " (含分辨率信息)"
        except Exception:
            pass
        return f"{_fmt_size(fp.stat().st_size)} 图片{dims_str}"

    return f"{_fmt_size(fp.stat().st_size)} {cat}"


# ═══════════════════════════════════════════════════════════════════
# search_by_content: LLM 语义搜索
# ═══════════════════════════════════════════════════════════════════

def search_by_content(directory: str, description: str,
                      limit: int = 10) -> str:
    """按语义描述搜索文件内容（非关键词匹配，基于 LLM 理解）。

    与 search_files 的区别:
      - search_files: 按文件名或关键词匹配（精确但死板）
      - search_by_content: LLM 阅读每个文件摘要，判断哪些匹配语义描述
        例: 搜"涉及违约金的合同" → LLM 能匹配"违约责任"、"赔偿条款"等

    触发场景:
      - "找出所有涉及违约金的合同"
      - "哪些文件讨论了 Q2 的销售数据？"
      - "找出包含价格信息的 Excel"
      - "有没有提到竞品分析的报告？"

    参数:
        directory:   搜索目录路径
        description: 语义描述（你想要找什么样的文件）
        limit:       最多返回多少条结果（默认 10）

    返回:
        匹配的文件路径列表 + 匹配理由。

    性能:
        - 最多扫描 100 个文件（超出则提示缩小范围）
        - >50MB 文件跳过内容提取
        - 用 Flash 模型做匹配（轻量、省 Token）
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(directory, write=False)
    if not ok:
        return msg

    dirpath = Path(msg)
    if not dirpath.exists() or not dirpath.is_dir():
        return f"⚠️  目录不存在: {dirpath}"

    # 收集文件
    files: List[Path] = []
    MAX_FILES = 100
    try:
        for item in sorted(dirpath.rglob("*")):
            if item.is_file():
                files.append(item)
                if len(files) > MAX_FILES:
                    break
    except (PermissionError, OSError) as exc:
        return f"⚠️  无法访问: {exc}"

    if not files:
        return f"📂 {dirpath}/ 中没有文件。"

    if len(files) > MAX_FILES:
        return (
            f"⚠️  文件夹包含超过 {MAX_FILES} 个文件。\n"
            f"💡 请缩小搜索范围（指定子目录或限定文件格式）。"
        )

    # 为每个文件生成摘要
    MAX_SIZE = 50 * 1024 * 1024
    entries: List[str] = []
    skipped = 0

    for i, fp in enumerate(files):
        if fp.stat().st_size > MAX_SIZE:
            skipped += 1
            continue
        try:
            rel = fp.relative_to(dirpath)
        except ValueError:
            rel = fp

        summary = _read_quick_summary(fp)
        entries.append(f"[{i}] {rel} ({_classify_file(fp.suffix)}): {summary}")

    if not entries:
        return "⚠️  没有可搜索的文件（所有文件都超过大小限制或无法读取）。"

    # 构建 LLM 提示词
    prompt = (
        f"用户想找: {description}\n\n"
        f"以下是目录 '{dirpath.name}/' 中的文件列表及摘要，请找出与用户描述"
        f"最相关的文件（最多 {limit} 个）。\n"
        f"对于每个匹配，简要说明为什么匹配。\n\n"
        + "\n".join(entries)
        + f"\n\n请只列出真正相关的文件，如果都不相关就说'未找到相关文件'。"
        f"按相关度排序，格式:\n"
        f"  [序号] 文件路径 — 匹配理由"
    )

    # 调用 Flash 做匹配（轻量省 Token）
    try:
        from src.llm import LLMClient
        client = LLMClient()
        result = client.chat(prompt, model="flash")
    except ImportError:
        return "⚠️  langchain-openai 未安装。pip install langchain-openai"
    except Exception as exc:
        return f"⚠️  语义搜索失败: {exc}"

    header = (
        f"🔍 语义搜索: \"{description}\"\n"
        f"   目录: {dirpath.name}/ ({len(files)} 个文件"
        + (f", 跳过 {skipped} 个超大文件)" if skipped else "")
        + f")\n"
        f"{'─' * 55}\n"
    )

    return header + (result or "未找到相关文件。")
