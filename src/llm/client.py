"""LLMClient — 统一的 LLM 调用接口。

══════════════════════════════════════════════════════════════════════
v0.5.0 新增。封装 Qwen3.6-Plus / Flash / OCR 三个模型的调用。

用法:
    from src.llm import LLMClient, ModelRouter
    from src.utils.config import get_config

    cfg = get_config()
    client = LLMClient(cfg)

    # 纯文本对话（自动路由模型）
    reply = client.chat("你好")

    # 多模态对话（文本 + 图片）
    reply = client.chat_with_image("/path/to/img.png", "这张图里有什么？")

    # 指定模型
    reply = client.chat("列出文件", model="flash")
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.llm.multimodal import (
    build_multimodal_message,
    encode_image_to_base64,
)
from src.llm.router import ModelRouter, RouterContext
from src.utils.logger import get_logger


class LLMClient:
    """统一的 LLM 调用客户端。

    封装了多模态消息构建、模型路由和 API 调用。
    对上层（AgentRunner / 工具函数）暴露最简单的接口。
    """

    def __init__(self, config: Any = None) -> None:
        """初始化 LLM 客户端。

        参数:
            config: Config 实例。不传则用全局配置。
        """
        from src.utils.config import get_config
        self._cfg = config or get_config()
        self._router = ModelRouter()
        self._logger = get_logger("llm.client")

    # ═════════════════════════════════════════════════════════════
    # 纯文本对话
    # ═════════════════════════════════════════════════════════════

    def chat(
        self,
        messages: Any,
        model: str = "auto",
        **kwargs: Any,
    ) -> str:
        """纯文本对话。

        参数:
            messages: 字符串（单条消息）或 LangChain 消息列表
            model:    "auto" | "plus" | "flash" | "ocr"
            **kwargs: 传给 ChatOpenAI.invoke() 的额外参数

        返回:
            LLM 的文本回复
        """
        # 延迟导入——只在真正调用时才加载 langchain
        try:
            from langchain_openai import ChatOpenAI
        except ImportError:
            raise ImportError("langchain-openai 未安装。pip install langchain-openai")

        # 解析 model
        model_id = self._resolve_model(model, messages if isinstance(messages, str) else "")

        # 创建 LLM 实例
        llm = ChatOpenAI(**self._cfg.to_llm_kwargs(model=model_id))

        # 标准化消息格式
        if isinstance(messages, str):
            msgs = [{"role": "user", "content": messages}]
        else:
            msgs = messages

        self._logger.debug("🤖 调用 %s (%d 条消息)", model_id, len(msgs) if isinstance(msgs, list) else 1)

        try:
            result = llm.invoke(msgs, **kwargs)
            return getattr(result, "content", str(result))
        except Exception as exc:
            self._logger.error("❌ LLM 调用失败 (%s): %s", model_id, exc)
            return f"⚠️  LLM 调用失败: {exc}"

    # ═════════════════════════════════════════════════════════════
    # 多模态对话（文本 + 图片）
    # ═════════════════════════════════════════════════════════════

    def chat_with_image(
        self,
        image_path: str,
        prompt: str = "请详细描述这张图片的内容。",
        *,
        model: str = "plus",
    ) -> str:
        """将图片发送给多模态 LLM 进行理解。

        这是 v0.5.0 最核心的方法——让 LLM "看到"图片。

        参数:
            image_path: 图片文件路径
            prompt:     关于图片的问题/指令
            model:      模型选择，默认 "plus"（多模态）

        返回:
            LLM 对图片的理解回复
        """
        fp = Path(image_path)
        if not fp.exists():
            return f"⚠️  文件不存在: {fp}"

        # Step 1: 编码图片
        img_data = encode_image_to_base64(fp)
        if img_data is None:
            return f"⚠️  不支持的图片格式: {fp.suffix}"

        # Step 2: 检查大小限制
        max_mb = self._cfg.image_max_base64_mb
        size_bytes = len(img_data["base64"])
        if size_bytes > max_mb * 1024 * 1024:
            return (
                f"⚠️  图片过大 ({img_data['file_size']})，超过限制 ({max_mb}MB)。\n"
                f"💡 建议: 压缩图片后重试，或使用本地图片查看器打开。"
            )

        # Step 3: 构建多模态消息
        msg = build_multimodal_message(prompt, [img_data])

        # Step 4: 调用多模态 LLM
        self._logger.info(
            "🖼️  多模态调用: %s (%dx%d, %s) -> %s",
            fp.name,
            img_data["width"] or 0,
            img_data["height"] or 0,
            img_data["file_size"],
            self._cfg.llm_model_plus,
        )

        try:
            from langchain_openai import ChatOpenAI
            llm = ChatOpenAI(**self._cfg.to_llm_kwargs(
                model=self._cfg.llm_model_plus
            ))
            result = llm.invoke([msg])
            reply = getattr(result, "content", str(result))

            # 附加元信息
            meta = (
                f"🖼️  {fp.name} ({img_data.get('width', '?')}×"
                f"{img_data.get('height', '?')} px, {img_data['file_size']})\n"
                f"{'─' * 55}\n"
            )
            return meta + reply

        except Exception as exc:
            self._logger.error("❌ 多模态调用失败: %s", exc)
            return f"⚠️  多模态调用失败: {exc}"

    # ═════════════════════════════════════════════════════════════
    # 路由
    # ═════════════════════════════════════════════════════════════

    def route(self, user_input: str, has_media: bool = False,
              file_paths: Optional[List[str]] = None,
              history_len: int = 0) -> str:
        """根据用户输入判断路由目标。

        返回: "plus" | "flash" | "ocr"
        """
        ctx = RouterContext(
            user_input=user_input,
            has_media=has_media,
            file_paths=file_paths or [],
            history_len=history_len,
        )
        return self._router.judge(ctx)

    def _resolve_model(self, model: str, user_input: str = "") -> str:
        """解析模型参数，返回实际的模型 ID。"""
        if model == "auto":
            route_key = self.route(user_input)
        else:
            route_key = model
        return self._cfg.get_model_for_routing(route_key)

    # ═════════════════════════════════════════════════════════════
    # 便捷方法
    # ═════════════════════════════════════════════════════════════

    def summarize(self, text: str, max_length: int = 200, *,
                  model: str = "flash") -> str:
        """用轻量模型对文本做摘要（省 Token）。"""
        prompt = (
            f"请用不超过 {max_length} 个字总结以下内容，"
            f"保留关键信息:\n\n{text[:5000]}"
        )
        return self.chat(prompt, model=model)

    def classify(self, text: str, labels: List[str], *,
                 model: str = "flash") -> str:
        """用轻量模型对文本做分类。"""
        label_str = ", ".join(labels)
        prompt = (
            f"将以下内容分类到以下类别之一: {label_str}。"
            f"只回复类别名称，不要解释。\n\n{text[:2000]}"
        )
        return self.chat(prompt, model=model).strip()
