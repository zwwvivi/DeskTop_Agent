"""Prompt 模板。

v0.5.0: 提供可加载的提示词模板文件。

模板:
  formatting_spec.md — 文档排版规范（合并、目录、页码、标题层级）
"""

from pathlib import Path
from typing import Optional

_PROMPTS_DIR = Path(__file__).resolve().parent


def load_prompt(name: str) -> Optional[str]:
    """加载提示词模板。

    参数:
        name: 模板文件名（如 "formatting_spec.md"）

    返回:
        模板内容字符串，文件不存在则返回 None
    """
    filepath = _PROMPTS_DIR / name
    if not filepath.exists():
        return None
    return filepath.read_text(encoding="utf-8")


def get_formatting_spec() -> str:
    """加载文档排版规范模板。"""
    return load_prompt("formatting_spec.md") or ""
