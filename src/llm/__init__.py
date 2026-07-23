"""LLM 客户端层 — 多模态大模型调用与路由。

v0.5.0 新增。提供:
  - LLMClient: 统一的 LLM 调用接口（文本 + 多模态）
  - ModelRouter: 根据输入自动选择 Plus/Flash/OCR
  - 多模态消息构建工具
"""

from src.llm.client import LLMClient
from src.llm.router import ModelRouter
from src.llm.multimodal import (
    encode_image_to_base64,
    build_multimodal_message,
    is_multimodal_request,
)

__all__ = [
    "LLMClient",
    "ModelRouter",
    "encode_image_to_base64",
    "build_multimodal_message",
    "is_multimodal_request",
]
