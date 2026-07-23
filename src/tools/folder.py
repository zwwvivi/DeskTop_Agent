"""Phase 3 文件夹智能整理 —— Agent 的"整理师"，批量分析和汇总文件夹内容。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读
══════════════════════════════════════════════════════════════════════

这 3 个工具实现"一键整理文件夹"的高频需求——自动遍历、分析、
生成结构化总结报告。支持 Markdown 终端输出和 Excel 文件导出。

工具清单:
  ★ analyze_folder         — 文件夹结构分析（类型/大小统计）
  ★ extract_folder_content — 文件夹内容批量提取（遍历 + 自动调用媒体工具）
  ★ generate_folder_report — 一键生成总结报告（Markdown/Excel/JSON）

安全保护:
  - 最大遍历 200 个文件
  - 单文件 >50MB 跳过内容读取
  - 所有路径经过沙箱校验

══════════════════════════════════════════════════════════════════════
v0.4.0 新增 — SRS F-01 / F-02 / F-03
══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# 辅助分类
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


def _read_file_summary(fp: Path, max_chars: int = 150) -> str:
    """读取单个文件的内容摘要。根据类型自动选择解析方式。"""
    ext = fp.suffix.lower()
    cat = _classify_file(ext)

    # 图片 → 调用 inspect_image
    if cat == "图片":
        try:
            from src.tools.media import inspect_image
            result = inspect_image(str(fp))
            # 从结果中提取粉色系占比那一行
            for line in result.splitlines():
                if "粉色系占比" in line or "粉色系" in line:
                    return line.strip()
            # fallback: 取前几行
            lines = [l.strip() for l in result.splitlines() if l.strip() and not l.startswith("─")]
            summary = " | ".join(lines[2:4]) if len(lines) >= 4 else result[:max_chars]
            return summary[:max_chars]
        except Exception:
            return f"{_fmt_size(fp.stat().st_size)} 图片"

    # PDF → 调用 read_pdf
    if ext == ".pdf":
        try:
            from src.tools.media import read_pdf
            result = read_pdf(str(fp), pages="1")
            text = result.split("── 第 1 页")[-1] if "── 第 1 页" in result else result
            return text.strip()[:max_chars]
        except Exception:
            return f"{_fmt_size(fp.stat().st_size)} PDF"

    # Office 文档 → 调用 read_document
    if ext in (".docx", ".xlsx", ".pptx"):
        try:
            from src.tools.media import read_document
            result = read_document(str(fp))
            # 提取第一段有效内容
            for line in result.splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("📑") and not stripped.startswith("─") \
                   and not stripped.startswith("格式") and not stripped.startswith("📝") \
                   and not stripped.startswith("📊") and not stripped.startswith("📋"):
                    return stripped[:max_chars]
            return result.replace("\n", " ")[:max_chars]
        except Exception:
            return f"{_fmt_size(fp.stat().st_size)} 文档"

    # 文本文件
    if cat == "文本":
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
            return text.strip()[:max_chars].replace("\n", " ")
        except Exception:
            return f"{_fmt_size(fp.stat().st_size)} 文本"

    # 其他
    return f"{_fmt_size(fp.stat().st_size)} {cat}"


def _build_tree(dirpath: Path, prefix: str = "", max_depth: int = 2,
                current_depth: int = 0) -> List[str]:
    """生成目录树状结构文本。"""
    if current_depth >= max_depth:
        return []
    lines = []
    try:
        items = sorted(dirpath.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    except (PermissionError, OSError):
        return [f"{prefix}(无法访问)"]

    for i, item in enumerate(items):
        is_last = i == len(items) - 1
        connector = "└── " if is_last else "├── "
        child_prefix = prefix + ("    " if is_last else "│   ")

        if item.is_dir():
            try:
                count = sum(1 for _ in item.iterdir())
            except (PermissionError, OSError):
                count = "?"
            lines.append(f"{prefix}{connector}📁 {item.name}/ ({count})")
            if current_depth + 1 < max_depth:
                lines.extend(_build_tree(item, child_prefix, max_depth, current_depth + 1))
        else:
            size = _fmt_size(item.stat().st_size)
            cat = _classify_file(item.suffix)
            emoji = {"图片": "🖼️", "文档": "📑", "文本": "📄", "压缩包": "📦",
                     "视频": "🎬", "音频": "🎵"}.get(cat, "📄")
            lines.append(f"{prefix}{connector}{emoji} {item.name} ({size})")
    return lines


# ═══════════════════════════════════════════════════════════════════
# F-01: 文件夹结构分析
# ═══════════════════════════════════════════════════════════════════

def analyze_folder(path: str = ".", depth: int = 2) -> str:
    """分析文件夹结构，返回树状图和按类型的文件统计。

    触发场景:
      - "看看这个项目里有什么"
      - "分析目录结构"

    参数:
        path:  文件夹路径，默认当前目录。
        depth: 遍历深度，默认 2 级。

    返回: 目录树 + 各类型文件统计 + 总大小 + 最近修改文件。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    dirpath = Path(msg)
    if not dirpath.exists():
        return f"⚠️  目录不存在: {dirpath}"
    if not dirpath.is_dir():
        return f"⚠️  '{dirpath}' 不是目录。"

    # 收集文件信息
    all_files: List[Tuple[str, str, int, float]] = []  # (name, category, size, mtime)
    try:
        for item in sorted(dirpath.rglob("*")):
            if item.is_file():
                cat = _classify_file(item.suffix)
                all_files.append((item.name, cat, item.stat().st_size, item.stat().st_mtime))
    except (PermissionError, OSError) as exc:
        return f"⚠️  无法访问: {exc}"

    # 目录树
    tree_lines = _build_tree(dirpath, max_depth=depth)
    total_size = sum(f[2] for f in all_files)
    file_count = len(all_files)

    # 类型统计
    cat_counts: Dict[str, int] = {}
    cat_sizes: Dict[str, int] = {}
    for _, cat, size, _ in all_files:
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        cat_sizes[cat] = cat_sizes.get(cat, 0) + size

    # 最近修改文件
    all_files.sort(key=lambda x: x[3], reverse=True)
    recent = all_files[:5]

    lines = [
        f"📂 文件夹分析: {dirpath.name}/",
        f"{'─' * 55}",
        f"📊 总计: {file_count} 个文件, {_fmt_size(total_size)}",
        "",
        f"📁 目录结构 (深度 {depth}):",
    ]
    lines.extend(tree_lines[:40])
    if len(tree_lines) > 40:
        lines.append(f"   ... 共 {len(tree_lines)} 行，已截断。")

    lines.append("")
    lines.append("📋 类型分布:")
    for cat, cnt in sorted(cat_counts.items(), key=lambda x: x[1], reverse=True):
        bar = "█" * min(cnt, 40)
        lines.append(f"   {cat:<6} {bar} {cnt} ({_fmt_size(cat_sizes.get(cat, 0))})")

    if recent:
        lines.append("")
        lines.append("🕐 最近修改:")
        for name, cat, size, mtime in recent:
            dt = datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            lines.append(f"   {dt}  {_classify_file(Path(name).suffix):<6} {name} ({_fmt_size(size)})")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════
# F-02: 文件夹内容批量提取
# ═══════════════════════════════════════════════════════════════════

def extract_folder_content(path: str, formats: str = "") -> str:
    """遍历文件夹，自动提取所有可识别文件的内容摘要。

    触发场景:
      - "总结这个文件夹里所有文件的内容"
      - "帮我看看这个项目里有什么"

    参数:
        path:    文件夹路径。
        formats: 限定格式，如 "pdf,docx,xlsx"。空字符串 = 全支持。

    返回: 每个文件的摘要列表，每个限 150 字符。

    限制: 最多 200 个文件，>50MB 文件跳过。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    dirpath = Path(msg)
    if not dirpath.exists() or not dirpath.is_dir():
        return f"⚠️  目录不存在: {dirpath}"

    # 解析限定格式
    allowed = set()
    if formats:
        allowed = {f".{f.strip().lstrip('.')}" for f in formats.split(",") if f.strip()}

    # 收集文件
    files: List[Path] = []
    try:
        for item in sorted(dirpath.rglob("*")):
            if item.is_file():
                if not allowed or item.suffix.lower() in allowed:
                    files.append(item)
    except (PermissionError, OSError) as exc:
        return f"⚠️  无法访问: {exc}"

    if not files:
        return f"📂 {dirpath}/ 中没有匹配的文件。"

    MAX_FILES = 200
    if len(files) > MAX_FILES:
        return (f"⚠️  文件夹包含 {len(files)} 个文件，超出上限 {MAX_FILES}。\n"
                f"💡 请缩小范围或指定 formats 参数过滤。")

    MAX_FILE_SIZE = 50 * 1024 * 1024
    lines = [f"📂 批量提取: {dirpath.name}/ ({len(files)} 个文件)", f"{'─' * 55}"]
    skipped = 0

    for i, fp in enumerate(files):
        size = fp.stat().st_size
        if size > MAX_FILE_SIZE:
            rel = fp.relative_to(dirpath)
            lines.append(f"  ⏭️  {rel} ({_fmt_size(size)}) — 过大，跳过")
            skipped += 1
            continue

        rel = fp.relative_to(dirpath)
        summary = _read_file_summary(fp)
        lines.append(f"  📄 {rel} ({_fmt_size(size)})")
        lines.append(f"     {summary}")

        # 进度保护：最多输出 500 行
        if len(lines) > 500:
            lines.append(f"  ... 还有 {len(files) - i - 1} 个文件未显示。")
            break

    if skipped:
        lines.append(f"\n⏭️  跳过了 {skipped} 个超大文件 (>50MB)。")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════
# F-03: 生成总结报告
# ═══════════════════════════════════════════════════════════════════

def generate_folder_report(path: str, output_format: str = "markdown",
                           output_path: str = "") -> str:
    """一键分析文件夹并生成结构化总结报告。

    触发场景:
      - "总结这个文件夹，输出为表格"
      - "把这个项目整理成 Excel 报告"
      - "直接显示文件夹里有什么"

    参数:
        path:          文件夹路径。
        output_format: 输出格式。支持:
                       "markdown" → Agent 直接在终端返回 Markdown 表格
                       "json"     → 返回 JSON 字符串
                       "xlsx"     → 生成 Excel 文件到 output_path
                       "html"     → 生成 HTML 文件到 output_path
        output_path:   导出文件路径（markdown/json 忽略此参数）。

    返回: Markdown/JSON 时直接返回内容；xlsx/html 时返回文件路径。

    限制: 最多 200 个文件，>50MB 跳过内容读取。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    dirpath = Path(msg)
    if not dirpath.exists() or not dirpath.is_dir():
        return f"⚠️  目录不存在: {dirpath}"

    # 收集数据
    files_data: List[Dict[str, str]] = []
    MAX_FILES = 200
    MAX_SIZE = 50 * 1024 * 1024
    skipped = 0

    try:
        items = sorted(dirpath.rglob("*"))
    except (PermissionError, OSError) as exc:
        return f"⚠️  无法访问: {exc}"

    file_items = [i for i in items if i.is_file()]
    if len(file_items) > MAX_FILES:
        return (f"⚠️  文件夹包含 {len(file_items)} 个文件，超出上限 {MAX_FILES}。\n"
                f"💡 请指定子目录缩小范围。")

    for i, fp in enumerate(file_items):
        size = fp.stat().st_size
        cat = _classify_file(fp.suffix)
        mtime = datetime.datetime.fromtimestamp(fp.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        rel = str(fp.relative_to(dirpath))

        summary = ""
        if size <= MAX_SIZE:
            summary = _read_file_summary(fp)

        files_data.append({
            "index": str(i + 1),
            "name": fp.name,
            "type": cat,
            "size_str": _fmt_size(size),
            "size_bytes": size,
            "mtime": mtime,
            "summary": summary[:150],
            "rel_path": rel,
        })

    if skipped:
        files_data.append({
            "index": "-", "name": f"(已跳过 {skipped} 个超大文件)",
            "type": "-", "size_str": "-", "mtime": "-",
            "summary": "文件超过 50MB 限制", "rel_path": "-",
        })

    # ── 输出 Markdown ──
    if output_format in ("markdown", "md"):
        lines = [
            f"## 📂 文件夹总结：{dirpath.name}/",
            "",
            f"| # | 文件名 | 类型 | 大小 | 修改时间 | 摘要 | 路径 |",
            f"|---|--------|------|------|----------|------|------|",
        ]
        for fd in files_data:
            summary_escaped = fd["summary"].replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {fd['index']} | {fd['name']} | {fd['type']} | {fd['size_str']} "
                f"| {fd['mtime']} | {summary_escaped} | {fd['rel_path']} |"
            )
        return "\n".join(lines)

    # ── 输出 JSON ──
    if output_format == "json":
        return json.dumps({"folder": str(dirpath), "total_files": len(files_data),
                           "data": files_data}, ensure_ascii=False, indent=2)

    # ── 输出 Excel ──
    if output_format == "xlsx":
        if not output_path:
            output_path = str(dirpath / "folder_summary.xlsx")
        ok2, msg2 = sandbox.validate(output_path, write=True)
        if not ok2:
            return msg2

        try:
            import openpyxl
            from openpyxl.styles import Font, Alignment, PatternFill
        except ImportError:
            return "⚠️  openpyxl 未安装。pip install openpyxl"

        try:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "文件夹总结"
            headers = ["序号", "文件名称", "文件类型", "大小", "修改时间", "内容摘要", "相对路径"]
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")

            for ci, h in enumerate(headers):
                c = ws.cell(row=1, column=ci + 1, value=h)
                c.font = header_font
                c.fill = header_fill
                c.alignment = Alignment(horizontal="center")

            for ri, fd in enumerate(files_data):
                ws.cell(row=ri + 2, column=1, value=fd["index"])
                ws.cell(row=ri + 2, column=2, value=fd["name"])
                ws.cell(row=ri + 2, column=3, value=fd["type"])
                ws.cell(row=ri + 2, column=4, value=fd["size_str"])
                ws.cell(row=ri + 2, column=5, value=fd["mtime"])
                ws.cell(row=ri + 2, column=6, value=fd["summary"])
                ws.cell(row=ri + 2, column=7, value=fd["rel_path"])

            ws.column_dimensions["A"].width = 6
            ws.column_dimensions["B"].width = 30
            ws.column_dimensions["C"].width = 10
            ws.column_dimensions["D"].width = 12
            ws.column_dimensions["E"].width = 18
            ws.column_dimensions["F"].width = 50
            ws.column_dimensions["G"].width = 30

            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            wb.save(output_path)
            return f"✅ 已生成 Excel 报告: {output_path} ({len(files_data)} 条记录)"

        except Exception as exc:
            return f"⚠️  生成失败: {exc}"

    # ── 输出 HTML ──
    if output_format == "html":
        if not output_path:
            output_path = str(dirpath / "folder_summary.html")
        ok2, msg2 = sandbox.validate(output_path, write=True)
        if not ok2:
            return msg2

        rows_html = ""
        for fd in files_data:
            rows_html += (
                f"<tr><td>{fd['index']}</td><td>{fd['name']}</td><td>{fd['type']}</td>"
                f"<td>{fd['size_str']}</td><td>{fd['mtime']}</td>"
                f"<td>{fd['summary']}</td><td>{fd['rel_path']}</td></tr>"
            )

        html = f"""<!DOCTYPE html>
<html lang="zh">
<head><meta charset="UTF-8"><title>文件夹总结: {dirpath.name}</title>
<style>
  body {{ font-family: -apple-system, sans-serif; margin: 20px; }}
  table {{ border-collapse: collapse; width: 100%; }}
  th {{ background: #4472C4; color: #fff; padding: 8px; text-align: left; }}
  td {{ padding: 6px 8px; border-bottom: 1px solid #ddd; }}
  tr:hover {{ background: #f5f5f5; }}
</style></head>
<body>
  <h2>📂 文件夹总结: {dirpath.name}/</h2>
  <p>共 {len(files_data)} 个文件</p>
  <table>
    <tr><th>#</th><th>文件名</th><th>类型</th><th>大小</th><th>修改时间</th><th>摘要</th><th>路径</th></tr>
    {rows_html}
  </table>
</body></html>"""

        try:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            Path(output_path).write_text(html, encoding="utf-8")
            return f"✅ 已生成 HTML 报告: {output_path} ({len(files_data)} 条记录)"
        except Exception as exc:
            return f"⚠️  生成失败: {exc}"

    return f"⚠️  不支持的输出格式: {output_format}。支持: markdown, json, xlsx, html"
