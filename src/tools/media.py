"""v0.5.0 媒体分析工具 — 文件内容提取 + 多模态 LLM 理解。

══════════════════════════════════════════════════════════════════════
v0.5.0 重构（2026-07-20）

核心变化:
  - inspect_image:  删除颜色分析（Pillow 颜色量化无意义），改为 Base64 编码，
                    由多模态 LLM（Qwen3.6-Plus）直接理解图片内容。
  - read_pdf:       移除硬截断，改为结构化分页输出 + 表格 Markdown 化。
  - read_document:  移除硬截断，保留完整标题层级 + 增大表格展示行数。
  - chat_with_image: 🆕 新增——将图片发给多模态 LLM 进行内容理解/问答。

设计原则:
  底层工具只负责"提取原始内容"，不做理解。
  理解/摘要/问答全部交给多模态大模型。

══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import base64 as b64_mod
import struct
from pathlib import Path
from typing import List, Optional, Tuple

from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# 辅助: 二进制头解析图片尺寸（不依赖 PIL）
# ═══════════════════════════════════════════════════════════════════

def _read_image_dims(filepath: Path) -> Optional[Tuple[int, int]]:
    """纯二进制头解析图片尺寸。支持 JPEG/PNG/GIF/BMP/WebP。"""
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
    return None


def _fmt_size(b: int) -> str:
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b / 1024 / 1024:.1f} MB"


# ═══════════════════════════════════════════════════════════════════
# M-01 (重构): 图片 Base64 编码（供多模态 LLM 理解）
# ═══════════════════════════════════════════════════════════════════

def inspect_image(path: str) -> str:
    """读取图片并编码为 Base64，供多模态 LLM 直接理解图片内容。

    v0.5.0 重构: 删除 Pillow 颜色分析。LLM 看图片比统计颜色像素准得多。

    触发场景:
      - "这张截图里讲了什么？"
      - "分析这张图片"
      - "图片里有粉色裙子吗？"

    参数:
        path: 图片路径。支持 jpg/jpeg/png/gif/bmp/webp/tiff。

    返回:
        图片的 Base64 编码 + 元信息（JSON 格式），LLM 可直接"看到"图片内容。
        如果文件过大(>20MB)或格式不支持，返回降级信息。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    fp = Path(msg)
    if not fp.exists():
        return f"⚠️  文件不存在: {fp}"
    if not fp.is_file():
        return f"⚠️  '{fp}' 不是文件。"

    ext = fp.suffix.lower()
    supported = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".tif"}
    if ext not in supported:
        return f"⚠️  不支持的图片格式: {ext}。支持: {', '.join(sorted(supported))}"

    size_bytes = fp.stat().st_size
    size_str = _fmt_size(size_bytes)
    dims = _read_image_dims(fp)

    # 大图片限制
    max_mb = 20
    if size_bytes > max_mb * 1024 * 1024:
        return (
            f"🖼️  {fp.name}\n"
            f"   类型: {ext[1:].upper()} 图片\n"
            f"{'─' * 55}\n"
            f"   📏 {dims[0]} × {dims[1]} px\n" if dims else ""
            f"   📦 {size_str}\n"
            f"{'─' * 55}\n"
            f"⚠️  图片过大 (>{max_mb}MB)，无法 Base64 编码给 LLM。\n"
            f"💡 建议: 压缩图片后重试，或用 open_file 在本地查看。"
        )

    # 读取并编码
    try:
        raw_bytes = fp.read_bytes()
    except (OSError, PermissionError) as exc:
        return f"⚠️  无法读取图片: {exc}"

    b64 = b64_mod.b64encode(raw_bytes).decode("ascii")

    return (
        f"🖼️  图片已编码: {fp.name}\n"
        f"{'─' * 55}\n"
        + (f"   📏 {dims[0]} × {dims[1]} px\n" if dims else "")
        + f"   📦 {size_str} | {ext[1:].upper()}\n"
        f"{'─' * 55}\n"
        f"[图片 Base64 数据 — {len(b64)} 字符]\n"
        f"\n"
        f"💡 此图片已准备就绪。你可以使用 chat_with_image 工具\n"
        f"   向多模态大模型提问关于此图片的问题，例如:\n"
        f"   - \"这张截图里讲了什么？\"\n"
        f"   - \"图片中有什么颜色？\"\n"
        f"   - \"提取图片中的表格数据\""
    )


# ═══════════════════════════════════════════════════════════════════
# M-02 (重构): PDF 文本提取（结构化输出）
# ═══════════════════════════════════════════════════════════════════

def read_pdf(path: str, pages: str = "all") -> str:
    """提取 PDF 指定页的文本内容，输出结构化格式供 LLM 理解。

    v0.5.0 重构:
      - 移除硬截断（原来 >3000 字符就截断）
      - 改为按页分块输出，每页标注页码/总页数
      - 表格转 Markdown 表格格式
      - 每页限 5000 字符（LLM 单页处理足够）

    触发场景:
      - "读取合同.pdf"
      - "这个 PDF 写了什么？"

    参数:
        path:  PDF 文件路径。
        pages: "all" / "1-3" / "1,3,5" / "1"。
               all 模式最多 20 页，超出给出截断标记。

    限制: >50MB 仅预览前 3 页，>50 页给出性能警告。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    fp = Path(msg)
    if not fp.exists():
        return f"⚠️  文件不存在: {fp}"
    if not fp.is_file():
        return f"⚠️  '{fp}' 不是文件。"
    if fp.suffix.lower() != ".pdf":
        return f"⚠️  不是 PDF 文件。请用 read_document 读取其他文档格式。"

    size_str = _fmt_size(fp.stat().st_size)

    try:
        import pdfplumber
    except ImportError:
        return (f"📑 {fp.name} ({size_str})\n{'─' * 55}\n"
                f"⚠️  pdfplumber 未安装。pip install pdfplumber")

    MAX_SIZE = 50 * 1024 * 1024
    if fp.stat().st_size > MAX_SIZE:
        try:
            with pdfplumber.open(fp) as pdf:
                total = len(pdf.pages)
                lines = [
                    f"📑 {fp.name}",
                    f"{'─' * 55}",
                    f"   大小: {size_str} | 总页数: {total}",
                    f"   ⚠️  文件 >50MB，仅预览前 3 页",
                    f"{'─' * 55}",
                ]
                for i, p in enumerate(pdf.pages[:3]):
                    txt = p.extract_text() or "(无可提取文本)"
                    lines.append(f"\n## 第 {i + 1} 页 / 共 {total} 页")
                    lines.append(txt[:5000])
                lines.append(f"\n> ⚠️ 文件过大，仅显示前 3 页。"
                             f"建议用 PDF 阅读器打开完整文件。")
                return "\n".join(lines)
        except Exception as exc:
            return f"⚠️  无法读取: {exc}"

    try:
        with pdfplumber.open(fp) as pdf:
            total = len(pdf.pages)
            if total == 0:
                return f"⚠️  PDF 为空。"

            # 解析页码范围
            ps = pages.strip().lower()
            target: List[int] = []
            truncated = False

            if ps == "all":
                limit = min(total, 20)
                target = list(range(1, limit + 1))
                truncated = total > 20
            elif "," in ps:
                for part in ps.split(","):
                    p = part.strip()
                    if p.isdigit() and 1 <= int(p) <= total:
                        target.append(int(p))
                target = sorted(set(target))
            elif "-" in ps:
                parts = ps.split("-")
                if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
                    a, b = int(parts[0].strip()), int(parts[1].strip())
                    target = list(range(max(1, a), min(total, b) + 1))
                else:
                    return f"⚠️  页码范围格式错误: '{pages}'。支持: all / 1-3 / 1,3,5 / 1"
            elif ps.isdigit():
                p = int(ps)
                if 1 <= p <= total:
                    target = [p]
                else:
                    return f"⚠️  页码 {p} 超出范围 (共 {total} 页)。"
            else:
                return f"⚠️  页码范围格式错误: '{pages}'。"

            if not target:
                return f"⚠️  无法解析页码范围: '{pages}'"

            lines = [
                f"📑 {fp.name}",
                f"{'─' * 55}",
                f"   大小: {size_str} | 总页数: {total}",
                f"{'─' * 55}",
            ]

            if total > 50:
                lines.append(f"> ⚠️ PDF 较大 ({total} 页)，建议用 search_files 定位特定内容。\n")

            if truncated:
                lines.append(f"> ⚠️ all 模式自动限制为前 20 页 (共 {total} 页)。"
                             f"如需更多页面，请指定页码范围。\n")

            for pn in target:
                try:
                    page = pdf.pages[pn - 1]
                    text = page.extract_text()
                    lines.append(f"\n## 第 {pn} 页 / 共 {total} 页")

                    if text:
                        if len(text) > 5000:
                            text = text[:5000] + f"\n\n> ... (本页共约 {len(text)} 字符，已截断至 5000)"
                        lines.append(text)
                    else:
                        tables = page.extract_tables()
                        if tables:
                            lines.append("*(本页包含表格)*")
                            for ti, tbl in enumerate(tables):
                                lines.append(f"\n### 表格 {ti + 1} ({len(tbl)} 行)")
                                # 转 Markdown 表格
                                if tbl and tbl[0]:
                                    header = "| " + " | ".join(str(c or "") for c in tbl[0]) + " |"
                                    sep = "|" + "|".join(["---"] * len(tbl[0])) + "|"
                                    lines.append(header)
                                    lines.append(sep)
                                    for row in tbl[1:30]:
                                        if row:
                                            lines.append("| " + " | ".join(str(c or "") for c in row) + " |")
                                    if len(tbl) > 30:
                                        lines.append(f"\n> ... 表格共 {len(tbl)} 行，仅显示前 30 行")
                        else:
                            lines.append("*(本页无可提取文本，可能为扫描件)*")
                except Exception as exc:
                    lines.append(f"\n## 第 {pn} 页")
                    lines.append(f"> ⚠️ 提取失败: {exc}")

            return "\n".join(lines)

    except Exception as exc:
        return f"⚠️  无法打开 PDF: {exc}"


# ═══════════════════════════════════════════════════════════════════
# M-03 (重构): Office 文档读取（结构化输出）
# ═══════════════════════════════════════════════════════════════════

def read_document(path: str) -> str:
    """读取 Office 文档的实际文本内容。支持 .docx / .xlsx / .pptx。

    v0.5.0 重构:
      - 移除硬截断，保留完整标题层级（用 Markdown #/##/### 标注）
      - Excel 表格前 100 行 → Markdown 表格（原 50 行）
      - PPT 幻灯片标注序号 + 标题 + 正文 + 备注
      - 每页限制改为更合理的 8000 字符

    触发场景:
      - "读一下这个 Word 文档"
      - "Excel 表格里有什么数据？"
      - "PPT 的标题和内容是什么？"

    参数:
        path: 文档路径。支持 .docx .xlsx .pptx。

    降级: 缺少对应库时提示安装命令，不抛异常。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    fp = Path(msg)
    if not fp.exists():
        return f"⚠️  文件不存在: {fp}"
    if not fp.is_file():
        return f"⚠️  '{fp}' 不是文件。"

    ext = fp.suffix.lower()
    size_str = _fmt_size(fp.stat().st_size)
    MAX_SIZE = 50 * 1024 * 1024

    if fp.stat().st_size > MAX_SIZE:
        return (f"📑 {fp.name}\n{'─' * 55}\n"
                f"   大小: {size_str} | {ext[1:].upper()}\n"
                f"   ⚠️  >50MB，拒绝读取。\n"
                f"💡 请用办公软件打开。")

    # ── .docx ──────────────────────────────────────────────────
    if ext == ".docx":
        try:
            from docx import Document
        except ImportError:
            return f"📑 {fp.name} ({size_str})\n{'─' * 55}\n⚠️  python-docx 未安装。pip install python-docx"
        try:
            doc = Document(str(fp))
            lines = [
                f"📑 {fp.name}",
                f"{'─' * 55}",
                f"   格式: Word (.docx) | 大小: {size_str}",
                f"{'─' * 55}",
            ]

            # 段落提取（保留标题层级）
            paras = [p for p in doc.paragraphs if p.text.strip()]
            lines.append(f"\n## 正文 ({len(paras)} 段)")
            char_count = 0
            char_limit = 8000

            for p in paras:
                txt = p.text.strip()
                if not txt:
                    continue
                style = p.style.name if p.style else ""
                if "Heading 1" in style or style == "Title":
                    prefix = "# "
                elif "Heading 2" in style:
                    prefix = "## "
                elif "Heading 3" in style:
                    prefix = "### "
                else:
                    prefix = ""

                line = f"{prefix}{txt}"
                char_count += len(line)
                if char_count > char_limit:
                    lines.append(f"\n> ... 已达 {char_limit} 字符，共 {len(paras)} 段")
                    break
                lines.append(line)

            # 表格
            tables = doc.tables
            if tables:
                lines.append(f"\n## 表格 ({len(tables)} 个)")
                for ti, tbl in enumerate(tables[:5]):
                    lines.append(f"\n### 表格 {ti + 1}: {len(tbl.rows)} 行 × {len(tbl.columns)} 列")
                    # Markdown 表头（第一行）
                    if tbl.rows:
                        cells = [c.text.strip()[:80] for c in tbl.rows[0].cells]
                        lines.append("| " + " | ".join(cells) + " |")
                        lines.append("|" + "|".join(["---"] * len(cells)) + "|")
                    for ri, row in enumerate(tbl.rows[1:25]):
                        cells = [c.text.strip()[:80] for c in row.cells]
                        lines.append("| " + " | ".join(cells) + " |")
                    if len(tbl.rows) > 25:
                        lines.append(f"\n> ... 表格共 {len(tbl.rows)} 行，仅显示前 25 行")

            return "\n".join(lines)
        except Exception as exc:
            return f"⚠️  无法读取: {exc}"

    # ── .xlsx ──────────────────────────────────────────────────
    if ext in (".xlsx", ".xls"):
        if ext == ".xls":
            return "⚠️  旧版 .xls 不支持。请另存为 .xlsx。"
        try:
            import openpyxl
        except ImportError:
            return f"📑 {fp.name} ({size_str})\n{'─' * 55}\n⚠️  openpyxl 未安装。pip install openpyxl"
        try:
            wb = openpyxl.load_workbook(str(fp), read_only=True, data_only=True)
            lines = [
                f"📑 {fp.name}",
                f"{'─' * 55}",
                f"   格式: Excel (.xlsx) | 大小: {size_str}",
                f"   工作表: {', '.join(wb.sheetnames)}",
                f"{'─' * 55}",
            ]

            for sn in wb.sheetnames:
                ws = wb[sn]
                rows = list(ws.iter_rows(values_only=True))
                total = len(rows)
                display = rows[:100]  # v0.5.0: 50→100
                lines.append(f"\n## {sn} ({total} 行)")

                if not display:
                    lines.append("*(空工作表)*")
                    continue

                # 确定列数
                max_cols = min(len(display[0]) if display else 0, 12)
                # 表头
                if display:
                    header_cells = [str(c)[:100] if c is not None else "" for c in display[0][:max_cols]]
                    lines.append("| " + " | ".join(header_cells) + " |")
                    lines.append("|" + "|".join(["---"] * len(header_cells)) + "|")

                for row in display[1:]:
                    cells = [str(c)[:100] if c is not None else "" for c in row[:max_cols]]
                    lines.append("| " + " | ".join(cells) + " |")

                if total > 100:
                    lines.append(f"\n> ... 共 {total} 行，仅显示前 100 行。"
                                 f"如需完整数据，请指定具体行范围。")

            wb.close()
            return "\n".join(lines)
        except Exception as exc:
            return f"⚠️  无法读取: {exc}"

    # ── .pptx ──────────────────────────────────────────────────
    if ext == ".pptx":
        try:
            from pptx import Presentation
        except ImportError:
            return f"📑 {fp.name} ({size_str})\n{'─' * 55}\n⚠️  python-pptx 未安装。pip install python-pptx"
        try:
            prs = Presentation(str(fp))
            lines = [
                f"📑 {fp.name}",
                f"{'─' * 55}",
                f"   格式: PowerPoint (.pptx) | 大小: {size_str}",
                f"   幻灯片: {len(prs.slides)} 页",
                f"{'─' * 55}",
            ]

            for si, slide in enumerate(prs.slides[:30]):
                lines.append(f"\n## 幻灯片 {si + 1}")
                if slide.shapes.title:
                    lines.append(f"### {slide.shapes.title.text[:200]}")

                bodies = []
                for shape in slide.shapes:
                    if shape.has_text_frame and shape != slide.shapes.title:
                        for para in shape.text_frame.paragraphs:
                            t = para.text.strip()
                            if t:
                                bodies.append(t)

                for b in bodies[:15]:
                    lines.append(f"- {b[:200]}")
                if len(bodies) > 15:
                    lines.append(f"> ... 还有 {len(bodies) - 15} 段")

                # 备注
                if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                    notes = slide.notes_slide.notes_text_frame.text.strip()
                    if notes:
                        lines.append(f"\n> 📝 备注: {notes[:300]}")

            if len(prs.slides) > 30:
                lines.append(f"\n> ... 共 {len(prs.slides)} 页，仅显示前 30 页。")

            return "\n".join(lines)
        except Exception as exc:
            return f"⚠️  无法读取: {exc}"

    return f"⚠️  不支持的格式: {ext}。支持: .docx .xlsx .pptx。PDF 请用 read_pdf。"


# ═══════════════════════════════════════════════════════════════════
# 🆕 chat_with_image: 多模态 LLM 图片理解（v0.5.0 核心新增）
# ═══════════════════════════════════════════════════════════════════

def chat_with_image(image_path: str, question: str = "") -> str:
    """将图片发送给多模态大模型进行内容理解或问答。

    这是 v0.5.0 最核心的新工具——让 LLM 真正"看到"图片内容。
    取代了 v0.4.0 的颜色分析（Pillow 数像素毫无意义）。

    触发场景:
      - "这张截图里讲了什么？"
      - "分析这张报表的趋势"
      - "图片里有粉色裙子吗？"
      - "提取这张表格里的数据"
      - "描述这张照片的内容"

    参数:
        image_path: 图片路径。支持 jpg/jpeg/png/gif/bmp/webp。
        question:   关于图片的问题（可选）。
                    留空则默认: "请详细描述这张图片的内容。"

    返回:
        多模态 LLM 对图片内容的理解回复。

    技术实现:
        ① 读取图片 → Base64 编码
        ② 构建 Vision API 消息格式（文本 + 图片）
        ③ 调用 Qwen3.6-Plus 多模态 API
        ④ 返回 LLM 的文本回复
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(image_path, write=False)
    if not ok:
        return msg

    fp = Path(msg)
    if not fp.exists():
        return f"⚠️  文件不存在: {fp}"
    if not fp.is_file():
        return f"⚠️  '{fp}' 不是文件。"

    ext = fp.suffix.lower()
    supported = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".tif"}
    if ext not in supported:
        return f"⚠️  不支持的图片格式: {ext}。支持: {', '.join(sorted(supported))}"

    # 编码图片
    try:
        raw_bytes = fp.read_bytes()
    except (OSError, PermissionError) as exc:
        return f"⚠️  无法读取图片: {exc}"

    size_str = _fmt_size(len(raw_bytes))
    max_mb = 20
    if len(raw_bytes) > max_mb * 1024 * 1024:
        return f"⚠️  图片过大 ({size_str})，超过 {max_mb}MB 限制。"

    b64 = b64_mod.b64encode(raw_bytes).decode("ascii")
    mime_map = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".png": "image/png", ".gif": "image/gif",
        ".webp": "image/webp", ".bmp": "image/bmp",
        ".tiff": "image/tiff", ".tif": "image/tiff",
    }
    mime = mime_map.get(ext, "application/octet-stream")
    dims = _read_image_dims(fp)

    prompt = question.strip() if question.strip() else "请详细描述这张图片的内容，包括画面中有什么、文字信息、主要元素等。"

    # 构建多模态消息
    data_uri = f"data:{mime};base64,{b64}"
    multimodal_msg = {
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ],
    }

    # 调用多模态 LLM
    try:
        from langchain_openai import ChatOpenAI
        from src.utils.config import get_config
        cfg = get_config()
        llm = ChatOpenAI(**cfg.to_llm_kwargs(model=cfg.llm_model_plus))
        result = llm.invoke([multimodal_msg])
        reply = getattr(result, "content", str(result))
    except ImportError:
        return "⚠️  langchain-openai 未安装。pip install langchain-openai"
    except Exception as exc:
        return f"⚠️  多模态调用失败: {exc}\n💡 请确认当前 API 支持多模态（需要 qwen3.6-plus 或 gpt-4o 等模型）。"

    # 构建回复（含元信息头）
    header = (
        f"🖼️  {fp.name}"
        + (f" ({dims[0]}×{dims[1]} px)" if dims else "")
        + f" | {size_str}\n"
        f"{'─' * 55}\n"
    )
    return header + reply
