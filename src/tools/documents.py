"""Phase 3 文档创建工具 —— Agent 的"笔"，用于创建和转换 Office 文档。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读
══════════════════════════════════════════════════════════════════════

这 5 个工具让 Agent 能够生成 Word/Excel/PDF/PPT 等办公文档，
支持 Markdown 语法作为输入，自动处理中文字体。

工具清单:
  ★ create_docx              — 创建 Word 文档 (Must Have)
  ★ create_xlsx              — 创建 Excel 表格 (Could Have)
  ★ create_pdf               — 创建 PDF 文档 (Should Have)
  ★ create_pptx              — 创建 PPT 演示文稿 (Could Have)
  ★ convert_markdown_to_docx — Markdown 转 Word (Could Have)

降级策略: 缺少对应库时提示安装命令，不抛异常、不阻断启动。

══════════════════════════════════════════════════════════════════════
v0.4.0 新增 — SRS D-01 / D-02 / D-03 / D-04 / D-05
══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# Markdown 解析辅助
# ═══════════════════════════════════════════════════════════════════

def _parse_markdown_lines(content: str) -> List[Dict[str, Any]]:
    """将 Markdown 文本解析为结构化的段落列表。

    支持: # / ## / ### 标题, **加粗**, *斜体*, - / * 列表, ``` 代码块, 普通段落。
    返回: [{"type": "h1"|"h2"|"h3"|"bold"|"italic"|"code"|"list"|"para", "text": "..."}, ...]
    """
    blocks: List[Dict[str, Any]] = []
    in_code_block = False
    code_lines: List[str] = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            if in_code_block:
                code_lines.append("")
            continue

        # 代码块
        if line.startswith("```"):
            if in_code_block:
                blocks.append({"type": "code", "text": "\n".join(code_lines)})
                code_lines = []
                in_code_block = False
            else:
                in_code_block = True
            continue
        if in_code_block:
            code_lines.append(raw_line)
            continue

        # 标题
        if line.startswith("### "):
            blocks.append({"type": "h3", "text": line[4:]})
        elif line.startswith("## "):
            blocks.append({"type": "h2", "text": line[3:]})
        elif line.startswith("# "):
            blocks.append({"type": "h1", "text": line[2:]})
        # 无序列表
        elif line.startswith("- ") or line.startswith("* "):
            blocks.append({"type": "list", "text": line[2:]})
        # 有序列表
        elif re.match(r"^\d+\.\s", line):
            blocks.append({"type": "list", "text": re.sub(r"^\d+\.\s", "", line)})
        else:
            blocks.append({"type": "para", "text": line})

    # 未闭合的代码块
    if in_code_block and code_lines:
        blocks.append({"type": "code", "text": "\n".join(code_lines)})

    return blocks


def _parse_inline_markup(paragraph, text: str):
    """将行内标记（**加粗**、*斜体*）应用到 python-docx 段落。"""
    # 简化处理：**text** → bold, *text* → italic
    parts = re.split(r"(\*\*.*?\*\*|\*[^*].*?\*)", text)
    for part in parts:
        if part.startswith("**") and part.endswith("**"):
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part.startswith("*") and part.endswith("*") and not part.startswith("**"):
            run = paragraph.add_run(part[1:-1])
            run.italic = True
        else:
            paragraph.add_run(part)


# ═══════════════════════════════════════════════════════════════════
# D-01: 创建 Word 文档
# ═══════════════════════════════════════════════════════════════════

def create_docx(path: str, title: str, content: str, style: str = "normal") -> str:
    """创建 Word (.docx) 文档。支持 Markdown 语法，自动适配中文字体。

    触发场景:
      - "帮我写一份周报，保存为 Word"
      - "把我说的整理成文档，标题是《会议纪要》"

    参数:
        path:    文件路径（如 "output/report.docx"）。
        title:   文档标题（作为 Heading 1）。
        content: 正文内容。支持 Markdown: # ## ### 标题, **加粗**, *斜体*, - 列表, ``` 代码块。
        style:   样式预设。"normal"(默认) / "formal" / "simple"。

    返回: 操作结果。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    fp = Path(msg)
    if not fp.suffix.lower() in (".docx", ".doc"):
        fp = fp.with_suffix(".docx")

    try:
        from docx import Document
        from docx.shared import Pt, Inches, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
    except ImportError:
        return "⚠️  python-docx 未安装。pip install python-docx"

    try:
        doc = Document()

        # 设置默认字体
        doc_style = doc.styles["Normal"]
        font = doc_style.font
        font.name = "Microsoft YaHei" if style == "formal" else "Arial"

        # 标题
        h = doc.add_heading(title, level=1)
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # 样式预设
        if style == "formal":
            font.size = Pt(12)
        elif style == "simple":
            font.size = Pt(11)

        # 解析 Markdown 并写入
        blocks = _parse_markdown_lines(content)
        for block in blocks:
            t = block["type"]
            text = block["text"]
            if t == "h1":
                h = doc.add_heading(text, level=1)
            elif t == "h2":
                doc.add_heading(text, level=2)
            elif t == "h3":
                doc.add_heading(text, level=3)
            elif t == "code":
                p = doc.add_paragraph()
                run = p.add_run(text)
                run.font.name = "Menlo"
                run.font.size = Pt(10)
            elif t == "list":
                p = doc.add_paragraph(style="List Bullet")
                _parse_inline_markup(p, text)
            else:
                p = doc.add_paragraph()
                _parse_inline_markup(p, text)

        fp.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(fp))
        return f"✅ 已创建 Word 文档: {fp.name} ({fp.stat().st_size} 字节)"

    except Exception as exc:
        return f"⚠️  创建失败: {exc}"


# ═══════════════════════════════════════════════════════════════════
# D-02: 创建 Excel 表格
# ═══════════════════════════════════════════════════════════════════

def create_xlsx(path: str, data: str, sheet_name: str = "Sheet1") -> str:
    """创建 Excel (.xlsx) 文件。首行自动加粗作为表头。

    触发场景:
      - "把这组数据保存为 Excel"
      - "导出一个表格"

    参数:
        path:       文件路径。
        data:       数据。支持: ① JSON 二维数组 '[["姓名","年龄"],["张三",25]]'
                    ② CSV 字符串 "姓名,年龄\\n张三,25"
        sheet_name: 工作表名称。

    返回: 操作结果。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    fp = Path(msg)
    if fp.suffix.lower() not in (".xlsx",):
        fp = fp.with_suffix(".xlsx")

    try:
        import openpyxl
        from openpyxl.styles import Font, Alignment
    except ImportError:
        return "⚠️  openpyxl 未安装。pip install openpyxl"

    # 解析数据
    rows: List[List[str]] = []
    data = data.strip()
    if data.startswith("["):
        try:
            parsed = json.loads(data)
            if isinstance(parsed, list) and all(isinstance(r, list) for r in parsed):
                rows = [[str(c) for c in r] for r in parsed]
        except json.JSONDecodeError:
            return "⚠️  JSON 格式错误。请提供有效的二维数组。"
    else:
        # CSV 格式
        for line in data.splitlines():
            rows.append([c.strip() for c in line.split(",")])

    if not rows:
        return "⚠️  数据为空，无法创建表格。"

    try:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_name

        for ri, row in enumerate(rows):
            for ci, cell in enumerate(row):
                c = ws.cell(row=ri + 1, column=ci + 1, value=cell)
                if ri == 0:
                    c.font = Font(bold=True)
                    c.alignment = Alignment(horizontal="center")

        # 自动列宽
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=0)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 60)

        fp.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(fp))
        return f"✅ 已创建 Excel: {fp.name} ({len(rows)} 行, {fp.stat().st_size} 字节)"

    except Exception as exc:
        return f"⚠️  创建失败: {exc}"


# ═══════════════════════════════════════════════════════════════════
# D-03: 创建 PDF
# ═══════════════════════════════════════════════════════════════════

def create_pdf(path: str, title: str, content: str) -> str:
    """创建 PDF 文档。基于 reportlab（纯 Python，无系统依赖），支持中文。

    触发场景:
      - "把这份报告导出为 PDF"
      - "生成一个 PDF 合同"

    参数:
        path:    文件路径。
        title:   PDF 标题。
        content: 正文（支持 # / ## 标题, 普通段落, - 列表）。

    返回: 操作结果。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    fp = Path(msg)
    if fp.suffix.lower() != ".pdf":
        fp = fp.with_suffix(".pdf")

    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_CENTER, TA_LEFT
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError:
        return "⚠️  reportlab 未安装。pip install reportlab"

    try:
        fp.parent.mkdir(parents=True, exist_ok=True)
        doc = SimpleDocTemplate(str(fp), pagesize=A4,
                                leftMargin=25 * mm, rightMargin=25 * mm,
                                topMargin=20 * mm, bottomMargin=20 * mm)

        # 尝试注册中文字体
        chinese_font = "Helvetica"
        font_paths = [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
        for fpath in font_paths:
            if os.path.exists(fpath):
                try:
                    pdfmetrics.registerFont(TTFont("ChineseFont", fpath))
                    chinese_font = "ChineseFont"
                    break
                except Exception:
                    continue

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle("CNTitle", parent=styles["Title"],
                                     fontName=chinese_font, fontSize=20,
                                     alignment=TA_CENTER, spaceAfter=12)
        h1_style = ParagraphStyle("CNH1", parent=styles["Heading1"],
                                  fontName=chinese_font, fontSize=16, spaceAfter=8)
        h2_style = ParagraphStyle("CNH2", parent=styles["Heading2"],
                                  fontName=chinese_font, fontSize=13, spaceAfter=6)
        body_style = ParagraphStyle("CNBody", parent=styles["Normal"],
                                    fontName=chinese_font, fontSize=11,
                                    leading=18, spaceAfter=4)

        story = []
        story.append(Paragraph(title, title_style))
        story.append(Spacer(1, 12))

        blocks = _parse_markdown_lines(content)
        for block in blocks:
            t = block["type"]
            text = block["text"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            if t in ("h1",):
                story.append(Paragraph(text, h1_style))
            elif t in ("h2", "h3"):
                story.append(Paragraph(text, h2_style))
            elif t == "code":
                story.append(Paragraph(f"<font face='Courier' size=9>{text}</font>", body_style))
            elif t == "list":
                story.append(Paragraph(f"• {text}", body_style))
            else:
                story.append(Paragraph(text, body_style))

        doc.build(story)
        return f"✅ 已创建 PDF: {fp.name} ({fp.stat().st_size} 字节)"

    except Exception as exc:
        return f"⚠️  创建失败: {exc}"


# ═══════════════════════════════════════════════════════════════════
# D-04: 创建 PPT
# ═══════════════════════════════════════════════════════════════════

def create_pptx(path: str, title: str, slides: str) -> str:
    """创建 PowerPoint (.pptx) 演示文稿。

    触发场景:
      - "把这个大纲做成 PPT"
      - "创建一份演示文稿"

    参数:
        path:   文件路径。
        title:  演示文稿总标题（作为第一页封面）。
        slides: JSON 数组，每项包含 "title" 和 "content"。
                例: [{"title":"背景","content":"项目背景说明..."}, ...]

    返回: 操作结果。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(path, write=True)
    if not ok:
        return msg

    fp = Path(msg)
    if fp.suffix.lower() != ".pptx":
        fp = fp.with_suffix(".pptx")

    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
    except ImportError:
        return "⚠️  python-pptx 未安装。pip install python-pptx"

    try:
        slides_data = json.loads(slides)
        if not isinstance(slides_data, list):
            return "⚠️  slides 必须是 JSON 数组。"

        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

        # 封面
        cover = prs.slides.add_slide(prs.slide_layouts[0])
        if cover.shapes.title:
            cover.shapes.title.text = title
        if len(cover.placeholders) > 1:
            cover.placeholders[1].text = f"共 {len(slides_data)} 页"

        # 内容页
        for slide_data in slides_data:
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            if slide.shapes.title:
                slide.shapes.title.text = slide_data.get("title", "")
            if len(slide.placeholders) > 1:
                content = slide_data.get("content", "")
                slide.placeholders[1].text = content[:5000]

        fp.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(fp))
        return f"✅ 已创建 PPT: {fp.name} ({len(slides_data) + 1} 页, {fp.stat().st_size} 字节)"

    except json.JSONDecodeError:
        return "⚠️  slides JSON 格式错误。"
    except Exception as exc:
        return f"⚠️  创建失败: {exc}"


# ═══════════════════════════════════════════════════════════════════
# D-05: Markdown 转 Word
# ═══════════════════════════════════════════════════════════════════

def convert_markdown_to_docx(md_path: str, docx_path: str = "") -> str:
    """将 Markdown 文件转换为 Word 文档。

    触发场景:
      - "把 README.md 转成 Word"
      - "转换这个 md 文件"

    参数:
        md_path:   源 .md 文件路径。
        docx_path: 目标 .docx 路径。不传则自动生成同目录同名 .docx。

    返回: 操作结果。
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(md_path, write=False)
    if not ok:
        return msg

    src = Path(msg)
    if not src.exists():
        return f"⚠️  文件不存在: {src}"
    if src.suffix.lower() not in (".md", ".markdown"):
        return f"⚠️  不是 Markdown 文件: {src}"

    if not docx_path:
        docx_path = str(src.with_suffix(".docx"))

    ok2, msg2 = sandbox.validate(docx_path, write=True)
    if not ok2:
        return msg2

    try:
        content = src.read_text(encoding="utf-8")
    except Exception as exc:
        return f"⚠️  无法读取源文件: {exc}"

    # 提取标题（第一个 # 行）
    title = src.stem
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("## "):
            title = stripped[2:]
            break

    return create_docx(docx_path, title, content)
