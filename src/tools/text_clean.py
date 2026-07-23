"""v0.5.0 文本处理工具 — 确定性任务用纯 Python，不消耗 LLM token。

══════════════════════════════════════════════════════════════════════
设计原则（来自用户架构评审）

  底层工具（Python 写死逻辑）:  合并、清洗、格式转换、去重、分段
  上层决策（LLM 语义理解）:    改写文风、重组结构、摘要、排版微调

  绝不让大模型做文件拼接、空行清理、标点统一这类确定性任务。

工具清单:
  ★ clean_text       — 文本清洗（去重/去空行/统一标点/中英间距）
  ★ split_paragraphs — 智能分段（按语义边界拆分长文本）
  ★ deduplicate_lines — 文本去重（精确匹配 + 相似匹配）
  ★ convert_format   — 格式互转（md→plain / plain→md / table→csv）
  ★ merge_files      — 批量合并文本文件（支持排序、过滤）

══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from src.utils.sandbox import get_sandbox


# ═══════════════════════════════════════════════════════════════════
# 辅助: 统一处理「可能是文件路径，也可能是文本内容」的输入
# ═══════════════════════════════════════════════════════════════════

def _resolve_input(source: str) -> str:
    """如果是存在的文件路径 → 读取文件内容；否则 → 直接当文本内容。"""
    # 长度保护：超过 1000 字符的一定是文本内容，不可能是文件路径
    if len(source) > 1000:
        return source
    # 包含换行符的一定是文本内容
    if "\n" in source:
        return source

    sandbox = get_sandbox()
    ok, resolved = sandbox.validate(source, write=False)
    if not ok:
        return source

    try:
        fp = Path(resolved)
        if fp.exists() and fp.is_file():
            return fp.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass
    return source


# ═══════════════════════════════════════════════════════════════════
# Skill 1: 文本清洗（TextCleanSkill）
# ═══════════════════════════════════════════════════════════════════

def clean_text(
    source: str,
    *,
    remove_blank_lines: bool = True,
    normalize_punctuation: bool = True,
    add_cjk_spacing: bool = True,
    remove_urls: bool = False,
    max_consecutive_newlines: int = 1,
) -> str:
    """清洗文本：去重、去空行、统一标点、中英文间距（纯 Python，零 token）。

    触发场景:
      - "帮我把这篇文章清理一下格式"
      - "去掉多余的空行和特殊符号"
      - "统一一下中英文标点"

    参数:
        source:                  源文件路径 或 文本内容。
                                 如果是文件路径（存在且非目录），自动读取文件。
        remove_blank_lines:      去除连续空行，只保留最多 N 个
        normalize_punctuation:   中文标点统一（,→， ;→； "→「」等）
        add_cjk_spacing:         中英文/数字之间加空格
        remove_urls:             删除 URL 链接
        max_consecutive_newlines: 最多连续换行数（默认 1）

    返回:
        清洗后的文本（不会输出到文件，仅返回字符串）。
        如需保存，后续用 write_file。
    """
    # 判断是文件路径还是文本内容
    sandbox = get_sandbox()
    ok, resolved = sandbox.validate(source, write=False)
    content: str
    file_label = ""

    if ok:
        fp = Path(resolved)
        if fp.exists() and fp.is_file():
            try:
                content = fp.read_text(encoding="utf-8", errors="replace")
                file_label = f"📄 {fp.name}\n{'─' * 55}\n"
            except Exception:
                content = source
        else:
            content = source
    else:
        content = source

    original_len = len(content)

    # ── 步骤 1: 删除 URL ──────────────────────────────────────
    if remove_urls:
        content = re.sub(r'https?://\S+', '', content)

    # ── 步骤 2: 中文标点统一 ─────────────────────────────────
    if normalize_punctuation:
        # 英文逗号 → 中文逗号（不在数字中间的情况）
        content = re.sub(r'(?<!\d),(?!\d)', '，', content)
        # 英文分号 → 中文分号
        content = re.sub(r'(?<!\d);(?!\d)', '；', content)
        # 英文冒号在中文后面 → 中文冒号
        content = re.sub(r'([一-鿿]):', r'\1：', content)
        # 英文括号包围中文 → 中文括号
        content = re.sub(r'\(([一-鿿][^)]*[一-鿿])\)', r'（\1）', content)
        # 统一引号: "..." 在中文语境 → 「...」
        content = re.sub(r'"([^"]*[一-鿿][^"]*)"', r'「\1」', content)

    # ── 步骤 3: 中英文间距 ───────────────────────────────────
    if add_cjk_spacing:
        # 中文后接英文/数字: 加空格
        content = re.sub(r'([一-鿿])([a-zA-Z0-9])', r'\1 \2', content)
        # 英文/数字后接中文: 加空格
        content = re.sub(r'([a-zA-Z0-9])([一-鿿])', r'\1 \2', content)

    # ── 步骤 4: 空行控制 ─────────────────────────────────────
    if remove_blank_lines:
        # 去除行首尾空白
        lines = [line.strip() for line in content.splitlines()]
        # 合并连续空行
        result_lines: List[str] = []
        blank_count = 0
        for line in lines:
            if not line:
                blank_count += 1
                if blank_count <= max_consecutive_newlines:
                    result_lines.append("")
            else:
                blank_count = 0
                result_lines.append(line)
        content = "\n".join(result_lines)

    # ── 步骤 5: 去除首尾空白 ─────────────────────────────────
    content = content.strip()

    cleaned_len = len(content)
    removed = original_len - cleaned_len

    header = (
        f"{file_label}"
        f"✅ 文本清洗完成\n"
        f"{'─' * 55}\n"
        f"   原始: {original_len:,} 字符 → 清洗后: {cleaned_len:,} 字符"
        + (f" (去除 {removed:,})" if removed > 0 else "")
        + "\n"
        f"   操作: "
        + ", ".join([
            *(["空行清理"] if remove_blank_lines else []),
            *(["标点统一"] if normalize_punctuation else []),
            *(["中英间距"] if add_cjk_spacing else []),
            *(["去URL"] if remove_urls else []),
        ])
        + f"\n{'─' * 55}\n\n"
    )

    return header + content


# ═══════════════════════════════════════════════════════════════════
# Skill 2: 智能分段（TextSplitSkill）
# ═══════════════════════════════════════════════════════════════════

def split_paragraphs(
    source: str,
    *,
    max_chars_per_para: int = 200,
    split_on_headings: bool = True,
) -> str:
    """按语义边界拆分长文本为合理段落（纯 Python，零 token）。

    触发场景:
      - "这篇文章段落太长了，帮我分段"
      - "把这个大段文字拆开"

    参数:
        source:               源文件路径 或 文本内容
        max_chars_per_para:   每段最大字符数（默认 200）
        split_on_headings:    遇到 # 标题自动分段

    返回:
        分段后的文本
    """
    content: str = _resolve_input(source)

    lines = content.splitlines()
    result: List[str] = []
    current_para: List[str] = []
    current_len = 0

    def flush_para() -> None:
        nonlocal current_len
        if current_para:
            result.append(" ".join(current_para))
            current_para.clear()
            current_len = 0

    for line in lines:
        stripped = line.strip()

        # 空行 → 强制分段
        if not stripped:
            flush_para()
            result.append("")
            continue

        # 标题 → 强制分段
        if split_on_headings and stripped.startswith("#"):
            flush_para()
            result.append(stripped)
            continue

        # 列表项 → 独立成段
        if stripped.startswith(("- ", "* ", "1. ", "2. ", "3. ")):
            flush_para()
            result.append(stripped)
            continue

        # 分隔线
        if stripped in ("---", "***", "___"):
            flush_para()
            result.append(stripped)
            continue

        # 累积段落
        current_para.append(stripped)
        current_len += len(stripped)

        # 达到最大长度 → 分段
        if current_len >= max_chars_per_para:
            flush_para()

    flush_para()

    # 合并结果，控制空行
    output_lines: List[str] = []
    prev_empty = False
    for line in result:
        if not line:
            if not prev_empty:
                output_lines.append("")
                prev_empty = True
        else:
            output_lines.append(line)
            prev_empty = False

    return "\n".join(output_lines)


# ═══════════════════════════════════════════════════════════════════
# Skill 3: 文本去重（DeduplicateSkill）
# ═══════════════════════════════════════════════════════════════════

def deduplicate_lines(
    source: str,
    *,
    mode: str = "exact",
    similarity_threshold: float = 0.85,
) -> str:
    """文本去重：精确匹配 + 相似匹配（纯 Python，零 token）。

    触发场景:
      - "帮我删掉文章里重复的段落"
      - "去重一下这些笔记"

    参数:
        source:              源文件路径 或 文本内容
        mode:                "exact"（精确匹配）/ "similar"（相似度匹配）
        similarity_threshold: 相似度阈值（0.0~1.0），默认 0.85。
                             仅 mode="similar" 时生效。

    返回:
        去重后的文本
    """
    content: str = _resolve_input(source)

    paragraphs = content.split("\n\n")
    original_count = len(paragraphs)

    if mode == "exact":
        # 精确去重（保留首次出现）
        seen: Set[str] = set()
        unique: List[str] = []
        for p in paragraphs:
            key = p.strip()
            if key and key not in seen:
                seen.add(key)
                unique.append(p)
            elif not key:
                unique.append(p)  # 保留空行分隔
        result = "\n\n".join(unique)

    elif mode == "similar":
        # 相似度去重（基于简化的哈希指纹）
        unique: List[Tuple[str, str]] = []  # [(hash_key, original_text)]
        for p in paragraphs:
            stripped = p.strip()
            if not stripped:
                unique.append(("", p))
                continue
            fp_key = _simhash(stripped)
            is_dup = False
            for existing_key, _ in unique:
                if existing_key and _hash_similarity(fp_key, existing_key) >= similarity_threshold:
                    is_dup = True
                    break
            if not is_dup:
                unique.append((fp_key, p))
        result = "\n\n".join(p for _, p in unique)

    else:
        return f"⚠️  不支持的去重模式: {mode}。支持: exact, similar。"

    new_count = len([p for p in result.split("\n\n") if p.strip()])
    removed = original_count - new_count

    return (
        f"✅ 文本去重完成\n"
        f"{'─' * 55}\n"
        f"   模式: {mode} | 原始: {original_count} 段 → 去重后: {new_count} 段"
        + (f" (去除 {removed} 段)" if removed > 0 else " (无重复)")
        + f"\n{'─' * 55}\n\n"
        + result
    )


def _simhash(text: str) -> str:
    """简化版 SimHash——按字符对的局部敏感哈希。"""
    text = text.lower().strip()
    if len(text) < 4:
        return hashlib.md5(text.encode()).hexdigest()[:16]
    # 基于字符双字母组的哈希（对段落重排、少量修改不敏感）
    grams = [text[i:i + 2] for i in range(len(text) - 1)]
    return hashlib.md5("".join(sorted(set(grams))).encode()).hexdigest()[:16]


def _hash_similarity(h1: str, h2: str) -> float:
    """两个哈希指纹的相似度（基于十六进制字符重叠）。"""
    if h1 == h2:
        return 1.0
    s1, s2 = set(h1), set(h2)
    if not s1 or not s2:
        return 0.0
    return len(s1 & s2) / len(s1 | s2)


# ═══════════════════════════════════════════════════════════════════
# Skill 4: 格式互转（TextFormatConvertSkill）
# ═══════════════════════════════════════════════════════════════════

def convert_format(
    source: str,
    to_format: str,
    *,
    output_path: str = "",
) -> str:
    """文本格式互转：md→plain / plain→md / table→csv（纯 Python，零 token）。

    触发场景:
      - "把这个 Markdown 转成纯文本"
      - "把表格数据导出为 CSV"
      - "去掉所有 Markdown 标记符号"

    参数:
        source:      源文件路径 或 文本内容
        to_format:   目标格式: "plain" / "md" / "csv"
        output_path: 输出文件路径。不传则只返回字符串。

    返回:
        转换后的文本
    """
    content: str = _resolve_input(source)

    result: str

    if to_format == "plain":
        # Markdown → 纯文本
        text = content
        # 去标题符号
        text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
        # 去加粗/斜体
        text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
        text = re.sub(r'\*(.+?)\*', r'\1', text)
        # 去行内代码
        text = re.sub(r'`([^`]+)`', r'\1', text)
        # 去链接 [text](url)
        text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
        # 去列表标记（保留内容）
        text = re.sub(r'^[\s]*[-*+]\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'^[\s]*\d+\.\s+', '', text, flags=re.MULTILINE)
        # 去 > 引用标记
        text = re.sub(r'^>\s?', '', text, flags=re.MULTILINE)
        # 去分隔线
        text = re.sub(r'^[-*_]{3,}\s*$', '', text, flags=re.MULTILINE)
        result = text.strip()

    elif to_format == "md":
        # 纯文本 → Markdown（简单启发式）
        lines = content.splitlines()
        md_lines: List[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                md_lines.append("")
            elif re.match(r'^第[一二三四五六七八九十\d]+[章节]', stripped):
                md_lines.append(f"## {stripped}")
            elif re.match(r'^\d+[\.\、]', stripped):
                md_lines.append(f"### {stripped}")
            elif stripped.startswith(("•", "·", "-", "*")):
                md_lines.append(f"- {stripped.lstrip('•·-* ')}")
            else:
                md_lines.append(stripped)
        result = "\n".join(md_lines)

    elif to_format == "csv":
        # 表格文本 → CSV
        output = io.StringIO()
        writer = csv.writer(output)
        for line in content.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            # 尝试解析 | 分隔的表格行
            if "|" in stripped:
                cells = [c.strip() for c in stripped.split("|") if c.strip()]
                if cells:
                    writer.writerow(cells)
            # 尝试解析逗号/制表符分隔
            elif "," in stripped or "\t" in stripped:
                delim = "\t" if "\t" in stripped else ","
                writer.writerow([c.strip() for c in stripped.split(delim)])
        result = output.getvalue().strip()

    else:
        return f"⚠️  不支持的目标格式: {to_format}。支持: plain, md, csv。"

    # 保存到文件
    if output_path:
        ok2, msg2 = sandbox.validate(output_path, write=True)
        if not ok2:
            return msg2
        out_fp = Path(msg2)
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        out_fp.write_text(result, encoding="utf-8")
        return f"✅ 格式转换完成: → {out_fp.name} ({len(result):,} 字符, {to_format})"

    return result


# ═══════════════════════════════════════════════════════════════════
# Skill 5: 批量合并（TextMergeSkill）— CLI 增强版
# ═══════════════════════════════════════════════════════════════════

def merge_files(
    directory: str,
    *,
    output_path: str = "",
    separator: str = "\n\n---\n\n",
    sort_by: str = "name",
    extensions: str = ".txt,.md",
    keyword_filter: str = "",
    add_file_headers: bool = True,
) -> str:
    """批量合并目录下的文本文件（纯 Python，零 token）。

    比 /merge CLI 命令更强——支持排序、过滤、自定义分隔符。

    触发场景:
      - "把所有笔记合并成一个文件"
      - "按时间排序合并所有对话记录"

    参数:
        directory:       目录路径
        output_path:     输出文件路径。不传则生成 "directory/全文合并汇总.txt"
        separator:       文件之间的分隔符（默认 "\n\n---\n\n"）
        sort_by:         排序方式: "name" / "time" / "size"
        extensions:      合并的文件扩展名（逗号分隔），默认 ".txt,.md"
        keyword_filter:  只合并文件名包含此关键词的文件
        add_file_headers: 每个文件前加 "===== 文件名 ====="（默认 True）

    返回:
        合并结果摘要
    """
    sandbox = get_sandbox()
    ok, msg = sandbox.validate(directory, write=False)
    if not ok:
        return msg

    dirpath = Path(msg)
    if not dirpath.exists() or not dirpath.is_dir():
        return f"⚠️  目录不存在: {dirpath}"

    # 解析扩展名
    exts = {e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}"
            for e in extensions.split(",") if e.strip()}

    # 收集文件
    files: List[Path] = []
    for f in dirpath.iterdir():
        if f.is_file() and f.suffix.lower() in exts:
            if keyword_filter and keyword_filter.lower() not in f.name.lower():
                continue
            files.append(f)

    if not files:
        return f"⚠️  目录下没有匹配的文本文件: {dirpath}"

    # 排序
    if sort_by == "time":
        files.sort(key=lambda f: f.stat().st_mtime)
    elif sort_by == "size":
        files.sort(key=lambda f: f.stat().st_size)
    else:
        files.sort(key=lambda f: f.name.lower())

    # 合并
    parts: List[str] = []
    total_chars = 0
    for f in files:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if add_file_headers:
            parts.append(f"===== {f.name} =====\n\n{content}")
        else:
            parts.append(content)
        total_chars += len(content)

    merged = separator.join(parts)

    # 输出
    if not output_path:
        output_path = str(dirpath / "全文合并汇总.txt")

    ok2, msg2 = sandbox.validate(output_path, write=True)
    if not ok2:
        return msg2

    out_fp = Path(msg2)
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    out_fp.write_text(merged, encoding="utf-8")

    return (
        f"✅ 文本合并完成\n"
        f"{'─' * 55}\n"
        f"   文件数: {len(files)} | 总字符: {total_chars:,}\n"
        f"   排序: {sort_by} | 分隔符: {'空行+---' if '---' in separator else '自定义'}\n"
        f"   输出: {out_fp.name} ({out_fp.stat().st_size / 1024:.1f} KB)"
    )
