"""Phase 3 系统集成工具 —— Agent 的"手"，用来操作操作系统。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读
══════════════════════════════════════════════════════════════════════

这 3 个工具让 Agent 能够与操作系统交互——打开文件、打开文件夹、
在文件管理器中定位文件。解决了"找到文件后还要手动翻 Finder"的痛点。

工具清单:
  ★ open_file         — 用默认应用打开文件
  ★ open_folder       — 在文件管理器中打开目录
  ★ reveal_in_finder  — 在 Finder 中选中文件（macOS 专有）

跨平台适配:
  macOS   → open 命令
  Windows → start 命令
  Linux   → xdg-open 命令

安全设计:
  所有工具的第一步都是 sandbox.validate(path, write=False)
  → 仅允许打开白名单目录内的文件/文件夹
  → 沙箱外路径会被拦截

══════════════════════════════════════════════════════════════════════
v0.4.0 新增 (2026-07-20) — 对应 SRS S-01 / S-02 / S-03
══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════════════════════════

def _get_system() -> str:
    """检测当前操作系统。

    返回: "Darwin" (macOS) | "Windows" | "Linux" | "Unknown"
    """
    return platform.system()


def _get_open_command(app: str = "default") -> list:
    """根据操作系统和指定应用返回打开命令。

    参数:
        app: 应用名称。"default" 表示使用系统默认应用。

    返回:
        命令列表，如 ["open"] 或 ["xdg-open"]
    """
    system = _get_system()

    if system == "Darwin":
        if app and app != "default":
            return ["open", "-a", app]
        return ["open"]
    elif system == "Windows":
        if app and app != "default":
            return ["start", app]
        return ["start", ""]
    elif system == "Linux":
        # xdg-open 不支持指定应用
        return ["xdg-open"]
    else:
        # 未知系统，尝试 xdg-open
        return ["xdg-open"]


# ═══════════════════════════════════════════════════════════════════
# 工具 1：打开文件（S-01）
# ═══════════════════════════════════════════════════════════════════

def open_file(path: str, app: str = "default") -> str:
    """用系统默认应用（或指定应用）打开文件。

    触发场景:
      - "帮我打开刚才生成的 PDF"
      - "用预览打开这张图片"
      - "打开 report.docx"

    参数:
        path: 文件路径（必须在沙箱白名单内）
        app:  应用名称。默认 "default" 用系统默认应用。
              指定应用名如 "Preview"、"Microsoft Word"、"WPS Office"
              （仅 macOS 和 Windows 支持指定应用）

    返回:
        操作结果说明。成功时显示文件路径和使用的应用。

    安全:
        仅做只读校验（write=False），不会修改文件。
        路径不在白名单内会被拦截。

    跨平台:
        macOS  → open [-a AppName] path
        Windows → start ["" | AppName] path
        Linux   → xdg-open path
    """
    sandbox = get_sandbox()

    # 安全校验（只读）
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    filepath = Path(msg)

    # 检查文件是否存在
    if not filepath.exists():
        return f"⚠️  文件不存在: {filepath}"

    if not filepath.is_file():
        return (
            f"⚠️  '{filepath}' 不是文件，是目录。\n"
            f"💡 请使用 open_folder(\"{filepath}\") 来打开文件夹。"
        )

    # 构建命令
    system = _get_system()
    if system == "Darwin":
        if app and app != "default":
            cmd = ["open", "-a", app, str(filepath)]
        else:
            cmd = ["open", str(filepath)]
    elif system == "Windows":
        if app and app != "default":
            cmd = ["start", app, str(filepath)]
        else:
            cmd = ["start", "", str(filepath)]
        # Windows start 需要 shell=True
        try:
            subprocess.run(cmd, shell=True, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            return f"⚠️  打开失败: {exc.stderr or exc}"
        except FileNotFoundError:
            return f"⚠️  找不到 'start' 命令，请确认系统环境正常。"
        app_label = f"用 {app}" if app and app != "default" else "用默认应用"
        return f"✅ 已打开: {filepath.name} ({app_label})"
    else:
        cmd = ["xdg-open", str(filepath)]

    # macOS / Linux: 执行打开命令
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        return f"⚠️  打开失败: {exc.stderr or exc}"
    except FileNotFoundError:
        if system == "Darwin":
            return f"⚠️  找不到 'open' 命令，请确认系统环境正常。"
        else:
            return f"⚠️  找不到 'xdg-open' 命令。请确认 Linux 桌面环境已安装。"

    app_label = f"用 {app}" if app and app != "default" else "用默认应用"
    return f"✅ 已打开: {filepath.name} ({app_label})"


# ═══════════════════════════════════════════════════════════════════
# 工具 2：打开文件夹（S-02）
# ═══════════════════════════════════════════════════════════════════

def open_folder(path: str = ".") -> str:
    """在系统文件管理器中打开指定目录。

    触发场景:
      - "打开当前文件夹"
      - "在 Finder 里打开 downloads"
      - "打开项目目录"

    参数:
        path: 目录路径。默认为 "."（当前工作目录/workspace 根目录）。

    返回:
        操作结果说明。

    跨平台:
        macOS  → open path  (Finder)
        Windows → start path (资源管理器)
        Linux   → xdg-open path (Nautilus / Dolphin 等)
    """
    sandbox = get_sandbox()

    # 安全校验（只读）
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    dirpath = Path(msg)

    # 目录不存在 → 尝试模糊匹配
    if not dirpath.exists():
        parent = dirpath.parent if dirpath.parent != dirpath else Path(sandbox.allowed_dirs[0])
        # 简单提示
        return (
            f"⚠️  目录不存在: {dirpath}\n"
            f"💡 试试: open_folder(\"{parent}\")"
        )

    # 如果是文件不是目录 → 引导用 open_file
    if not dirpath.is_dir():
        return (
            f"⚠️  '{dirpath}' 是文件，不是目录。\n"
            f"💡 请使用 open_file(\"{dirpath.name}\") 来打开文件。"
        )

    system = _get_system()

    if system == "Darwin":
        cmd = ["open", str(dirpath)]
    elif system == "Windows":
        cmd = ["start", "", str(dirpath)]
        try:
            subprocess.run(cmd, shell=True, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            return f"⚠️  打开失败: {exc.stderr or exc}"
        except FileNotFoundError:
            return f"⚠️  找不到 'start' 命令，请确认系统环境正常。"
        label = "Finder" if system == "Darwin" else ("资源管理器" if system == "Windows" else "文件管理器")
        return f"✅ 已在{label}中打开: {dirpath}"
    else:
        cmd = ["xdg-open", str(dirpath)]

    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        return f"⚠️  打开失败: {exc.stderr or exc}"
    except FileNotFoundError:
        if system == "Darwin":
            return f"⚠️  找不到 'open' 命令，请确认系统环境正常。"
        else:
            return f"⚠️  找不到 'xdg-open' 命令。"

    label = "Finder" if system == "Darwin" else ("资源管理器" if system == "Windows" else "文件管理器")
    return f"✅ 已在{label}中打开: {dirpath}"


# ═══════════════════════════════════════════════════════════════════
# 工具 3：在文件管理器中定位文件（S-03）
# ═══════════════════════════════════════════════════════════════════

def reveal_in_finder(path: str) -> str:
    """在文件管理器中高亮选中指定文件（不打开）。

    macOS 专属：使用 open -R 在 Finder 中选中文件。
    非 macOS 系统：降级为打开文件所在目录。

    触发场景:
      - "在 Finder 里帮我找到这个文件"
      - "帮我定位到刚创建的文件"
      - "显示这个文件在哪个目录"

    参数:
        path: 文件路径

    返回:
        操作结果说明。
    """
    sandbox = get_sandbox()

    # 安全校验（只读）
    ok, msg = sandbox.validate(path, write=False)
    if not ok:
        return msg

    filepath = Path(msg)

    if not filepath.exists():
        return f"⚠️  文件不存在: {filepath}"

    system = _get_system()

    if system == "Darwin":
        # macOS: open -R 在 Finder 中选中文件
        try:
            subprocess.run(
                ["open", "-R", str(filepath)],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            return f"⚠️  操作失败: {exc.stderr or exc}"
        except FileNotFoundError:
            return f"⚠️  找不到 'open' 命令，请确认系统环境正常。"

        return f"✅ 已在 Finder 中定位: {filepath.name}"

    # 非 macOS：降级为打开父目录
    parent_dir = filepath.parent
    try:
        if system == "Windows":
            subprocess.run(
                ["start", "", str(parent_dir)],
                shell=True,
                check=True,
                capture_output=True,
                text=True,
            )
        else:
            subprocess.run(
                ["xdg-open", str(parent_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        return (
            f"⚠️  当前系统不支持在文件管理器中直接选中文件。\n"
            f"💡 已尝试打开父目录: {parent_dir}\n"
            f"   请在目录中手动查找文件: {filepath.name}"
        )

    return (
        f"ℹ️  当前系统不支持直接选中文件（仅 macOS 支持）。\n"
        f"   已在文件管理器中打开父目录: {parent_dir}\n"
        f"   请手动查找: {filepath.name}"
    )


# ═══════════════════════════════════════════════════════════════════
# 工具 4：Pandoc 文档格式转换 🆕 v0.5.0
# ═══════════════════════════════════════════════════════════════════

def pandoc_convert(
    source: str,
    target: str = "",
    *,
    toc: bool = False,
    toc_depth: int = 3,
    reference_doc: str = "",
) -> str:
    """调用 Pandoc 做文档格式转换，支持 docx/md/pdf/html/txt 互转。

    这是文档排版流水线的核心工具。LLM 负责内容层面（去重、修正错别字、
    统一术语），Pandoc 负责格式层面（目录、页码、标题层级、字体）。

    触发场景:
      - "把这份 .docx 转成 .md 方便我查看"
      - "把整理好的 .md 转回 .docx，带目录"
      - "把 .md 导出为 PDF"

    参数:
        source:        源文件路径
        target:        目标文件路径。不传则自动生成同目录同名+目标后缀。
                       根据目标后缀自动判断输出格式:
                         .docx → Word 文档
                         .md   → Markdown
                         .pdf  → PDF（需安装 LaTeX 或 wkhtmltopdf）
                         .html → HTML 网页
                         .txt  → 纯文本
        toc:           是否生成目录（默认 False）
        toc_depth:     目录深度，默认 3 级
        reference_doc: Word 样式模板路径（仅 .docx 输出时生效）。
                       不传则用 Pandoc 默认样式。

    返回:
        操作结果。成功时输出文件路径和大小。

    依赖: 需要安装 Pandoc（https://pandoc.org/installing.html）
          macOS:  brew install pandoc
          Windows: choco install pandoc 或官网下载
          Linux:  sudo apt install pandoc

    实现原理:
        subprocess.run(["pandoc", source, "-o", target, ...])
        Pandoc 自己处理所有格式细节——目录生成、分页、字体嵌入等。
    """
    import shutil

    # 检查 pandoc 是否安装
    if not shutil.which("pandoc"):
        system = _get_system()
        if system == "Darwin":
            hint = "brew install pandoc"
        elif system == "Windows":
            hint = "choco install pandoc 或访问 https://pandoc.org/installing.html"
        else:
            hint = "sudo apt install pandoc"
        return (
            f"⚠️  Pandoc 未安装。\n"
            f"💡 安装命令: {hint}\n"
            f"   Pandoc 是文档格式转换的标准工具，用于:\n"
            f"   - docx ↔ md ↔ pdf ↔ html 互转\n"
            f"   - 自动生成目录、统一字体层级\n"
            f"   - 保证排版格式 100% 一致"
        )

    sandbox = get_sandbox()
    ok, msg = sandbox.validate(source, write=False)
    if not ok:
        return msg

    src = Path(msg)
    if not src.exists():
        return f"⚠️  文件不存在: {src}"

    # 自动生成目标路径
    if not target:
        # 根据源格式选择默认输出格式
        src_ext = src.suffix.lower()
        if src_ext in (".docx", ".doc"):
            target = str(src.with_suffix(".md"))
        elif src_ext in (".md", ".markdown"):
            target = str(src.with_suffix(".docx"))
        else:
            target = str(src.with_suffix(".md"))

    ok2, msg2 = sandbox.validate(target, write=True)
    if not ok2:
        return msg2

    dst = Path(msg2)

    # 确定输出格式
    dst_ext = dst.suffix.lower()
    format_map = {
        ".docx": "docx", ".doc": "docx",
        ".md": "markdown", ".markdown": "markdown",
        ".pdf": "pdf", ".html": "html", ".htm": "html",
        ".txt": "plain", ".rst": "rst", ".tex": "latex",
    }
    output_format = format_map.get(dst_ext)
    if output_format is None:
        return f"⚠️  不支持的目标格式: {dst_ext}。支持: docx, md, pdf, html, txt, rst, tex"

    # 构建 pandoc 命令
    cmd = ["pandoc", str(src), "-o", str(dst)]

    # 从 docx 读取时保持格式
    if src.suffix.lower() in (".docx", ".doc"):
        cmd += ["--from", "docx"]
        cmd += ["--wrap=none"]  # 不自动断行

    # 输出到 docx
    if dst_ext == ".docx":
        cmd += ["--to", "docx"]
        # 目录
        if toc:
            cmd += ["--toc", f"--toc-depth={toc_depth}"]
        # 样式模板
        if reference_doc:
            ref_path = Path(reference_doc).expanduser().resolve()
            if ref_path.exists():
                cmd += [f"--reference-doc={ref_path}"]
            else:
                return f"⚠️  样式模板不存在: {reference_doc}"

    # 输出到 PDF
    elif dst_ext == ".pdf":
        cmd += ["--to", "pdf"]
        if toc:
            cmd += ["--toc", f"--toc-depth={toc_depth}"]
        # PDF 引擎自动检测

    # 输出到 Markdown
    elif dst_ext in (".md", ".markdown"):
        cmd += ["--to", "markdown"]
        cmd += ["--wrap=none"]

    # 输出到 HTML
    elif dst_ext == ".html":
        cmd += ["--to", "html5", "--standalone"]
        if toc:
            cmd += ["--toc", f"--toc-depth={toc_depth}"]

    # 其他格式
    else:
        cmd += ["--to", output_format]

    # 执行转换
    try:
        import subprocess
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            return (
                f"⚠️  Pandoc 转换失败:\n"
                f"   {result.stderr.strip()[:500]}\n"
                f"💡 常见原因: 文件损坏、格式不支持、PDF 引擎未安装。"
            )
    except subprocess.TimeoutExpired:
        return "⚠️  Pandoc 转换超时（60s）。文件可能过大，请尝试拆分后转换。"
    except Exception as exc:
        return f"⚠️  转换失败: {exc}"

    size_str = ""
    try:
        kb = dst.stat().st_size / 1024
        size_str = f" | {kb:.1f} KB" if kb < 1024 else f" | {kb / 1024:.1f} MB"
    except Exception:
        pass

    extras = []
    if toc:
        extras.append(f"目录({toc_depth}级)")
    if reference_doc:
        extras.append(f"模板:{Path(reference_doc).name}")

    extra_str = f" ({', '.join(extras)})" if extras else ""
    return f"✅ Pandoc 转换完成{extra_str}: {src.name} → {dst.name}{size_str}"
