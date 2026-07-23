"""ModelRouter — 根据用户输入和上下文自动选择合适的模型。

══════════════════════════════════════════════════════════════════════
路由策略（v0.5.0）
══════════════════════════════════════════════════════════════════════

  用户消息 → Router.judge()
    ├── 含图片/PDF/Office 文件 → "plus"（多模态）
    ├── 明确 OCR 需求 → "ocr"
    ├── 简单单步操作 → "flash"（轻量高频）
    └── 默认 → "plus"

设计原因:
  - plus (qwen3.6-plus): 多模态 + 强 Function Calling，主力
  - flash (qwen3.6-flash): 响应快、Token 省，高频简单指令
  - ocr (qwen3.5-ocr): 专项文字提取，模糊扫描件兜底
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ── 简单指令关键词（路由到 Flash） ──────────────────────────────
_SIMPLE_PATTERNS = [
    "几点了", "今天几号", "星期几", "日期",
    "列表", "列出", "有什么文件", "有哪些",
    "创建文件夹", "新建文件夹", "建一个",
    "删除", "删掉",
    "帮我打开", "打开文件", "打开文件夹",
    "天气",
    "计算", "等于多少",
    "生成 UUID", "uuid",
    "Base64", "base64",
    "JSON 格式", "json",
    "环境变量",
]

# ── OCR 专项关键词（路由到 OCR 模型） ──────────────────────────
_OCR_PATTERNS = [
    "提取文字", "OCR", "ocr", "识别文字",
    "扫描件", "手写", "图片转文字",
    "把文字提取", "提取所有文字",
    "提取表格文字", "识别表格",
]

# ── 多模态关键词（需要 Plus 多模态能力） ────────────────────────
_MULTIMODAL_PATTERNS = [
    "图片里", "截图", "这张图", "写什么", "讲了什么",
    "看看这张", "分析这张", "照片",
    "PDF", "pdf", "合同", "文档",
    "Word", "word", "docx", "Excel", "excel", "xlsx",
    "PPT", "pptx",
]


@dataclass
class RouterContext:
    """路由上下文——Router.judge() 的输入参数。

    字段:
        user_input: 用户原始输入文本
        has_media:   是否包含图片/PDF/Office 文件引用
        file_paths:  涉及的文件路径列表（用于判断文件类型）
        history_len: 当前线程的历史消息数量
    """
    user_input: str
    has_media: bool = False
    file_paths: List[str] = field(default_factory=list)
    history_len: int = 0


class ModelRouter:
    """模型路由器。

    用法:
        router = ModelRouter()
        model_key = router.judge(RouterContext(
            user_input="这张截图讲了什么",
            has_media=True,
        ))
        # → "plus"
    """

    PLUS = "plus"
    FLASH = "flash"
    OCR = "ocr"

    def judge(self, ctx: RouterContext) -> str:
        """根据上下文判断应该使用哪个模型。

        返回: "plus" | "flash" | "ocr"
        """
        text = ctx.user_input

        # ── 规则 1: 含媒体文件 → 多模态 Plus ─────────────────
        if ctx.has_media:
            return self.PLUS

        # ── 规则 2: 明确 OCR 需求 → OCR 专项 ─────────────────
        if any(p in text for p in _OCR_PATTERNS):
            return self.OCR

        # ── 规则 3: 明确提到多模态内容 → Plus ────────────────
        if any(p in text for p in _MULTIMODAL_PATTERNS):
            return self.PLUS

        # ── 规则 4: 简单指令 → Flash ─────────────────────────
        if any(p in text for p in _SIMPLE_PATTERNS):
            return self.FLASH

        # ── 规则 5: 涉及文件路径但无媒体 → Plus（可能需要多步推理）─
        if ctx.file_paths:
            return self.PLUS

        # ── 规则 6: 长对话历史 → Plus（Flash 上下文窗口较小）─
        if ctx.history_len > 10:
            return self.PLUS

        # ── 默认: Plus ───────────────────────────────────────
        return self.PLUS

    def resolve_model_id(self, model_key: str, plus_id: str = "qwen3.6-plus",
                         flash_id: str = "qwen3.6-flash",
                         ocr_id: str = "qwen3.5-ocr") -> str:
        """将路由 key 转为实际的模型 ID。

        参数:
            model_key: "plus" | "flash" | "ocr"
            plus_id/flash_id/ocr_id: 对应的模型 ID

        返回:
            模型 ID 字符串
        """
        mapping = {
            self.PLUS: plus_id,
            self.FLASH: flash_id,
            self.OCR: ocr_id,
        }
        return mapping.get(model_key, plus_id)
