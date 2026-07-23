"""配置加载器 —— 从 .env 文件和环境变量读取所有设置。

═══════════════════════════════════════════════════════════════════════════════
初 学 者 必 读
═══════════════════════════════════════════════════════════════════════════════

这个模块负责"配置管理"——管理所有可以调整的设置项。

为什么需要集中管理配置？
  你的 agent 用到很多"可变"的值：
    - API 密钥（每人的不一样，绝对不能写死在代码里）
    - 模型名称（今天用 gpt-4o，明天可能换 gpt-4o-mini）
    - 温度参数（控制回答的随机性）
    - 日志级别（开发时 DEBUG，上线时 INFO）

  如果把这些值硬编码在代码里，每次修改都要改代码 → 容易出错。
  标准做法是放在 .env 文件 / 环境变量中，由 Config 类统一读取。

配置的优先级（后面的覆盖前面的）：
  ① 代码中的默认值（如 temperature=0.1）
  ② .env 文件中的值
  ③ 系统环境变量中的值（export 设置的）

.Config 和 LangChain 的关系：
  Config 本身和 LangChain 无关，但它产生的值会传给 LangChain：
    cfg.to_llm_kwargs()  → ChatOpenAI(model=..., temperature=..., ...)
    cfg.setup_langsmith() → LangSmith 追踪（LangChain 生态的可观测性工具）

═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 项目根目录定位
# ---------------------------------------------------------------------------
# 用 __file__（当前文件路径）向上找两级就是项目根目录
# src/utils/config.py → src/utils/ → src/ → AGENT/
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# ---------------------------------------------------------------------------
# 轻量级 dotenv 解析器
# ---------------------------------------------------------------------------
# python-dotenv 是一个流行的第三方库，用法是:
#   from dotenv import load_dotenv
#   load_dotenv()
#
# 但为了减少依赖，这里自己实现了一个最简版本。
# 它会读取 .env 文件，把 KEY=VALUE 行设置成环境变量。
# 如果已经装了 python-dotenv，可以直接用它替换下面的代码。
# ---------------------------------------------------------------------------

def _find_dotenv() -> Optional[Path]:
    """找到项目中的 .env 文件。

    查找顺序：
      ① 项目根目录 (AGENT/.env)
      ② 当前工作目录
    返回第一个找到的文件路径，都没找到则返回 None。
    """
    candidates = [
        _PROJECT_ROOT / ".env",
        Path.cwd() / ".env",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _load_dotenv() -> None:
    """解析 .env 文件并注入到 os.environ。

    支持的格式：
      KEY=value          → os.environ['KEY'] = 'value'
      KEY="value"        → 同上，去掉引号
      # 这是注释          → 忽略
      （空行）            → 忽略
      KEY = value        → 空格会被自动 trim 掉

    注意：如果环境变量已经存在（如 export 设置的），
          .env 文件中的值不会覆盖它（环境变量优先级更高）。
    """
    dotenv_path = _find_dotenv()
    if dotenv_path is None:
        return

    for line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        # 跳过空行和注释
        if not line or line.startswith("#") or "=" not in line:
            continue

        # 按第一个 = 号拆成 KEY 和 VALUE
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()

        # 如果 VALUE 被引号包裹，去掉引号
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]

        # 只在环境变量不存在时才设置（环境变量优先级 > .env）
        if key and key not in os.environ:
            os.environ[key] = value


# 模块被 import 时自动执行——加载 .env 文件
_load_dotenv()


# ======================================================================
# Config 数据类
# ======================================================================
# @dataclass 是 Python 3.7+ 的功能，自动生成 __init__、__repr__ 等方法。
# 每个字段的默认值从 os.getenv("变量名", "默认值") 读取。
# ======================================================================

@dataclass
class Config:
    """应用全局配置。

    所有字段都有默认值，API Key 除外（必须在 .env 中设置）。
    字段分为几组：LLM（大模型）、Agent（行为）、日志、LangSmith（可选）。

    使用方式:
        cfg = Config()
        issues = cfg.validate()
        if issues:
            for msg in issues:
                print(f"错误: {msg}")
    """

    # ==================================================================
    # LLM 大模型配置（这些值最终会传给 langchain_openai.ChatOpenAI）
    # ==================================================================

    # ★ 最关键的一个：OpenAI API 密钥。在 .env 中设为 OPENAI_API_KEY=sk-xxx
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")

    # 自定义 API 地址（如果你用的是代理或国产模型，改这个）
    # 例如：OPENAI_BASE_URL=https://api.deepseek.com/v1
    openai_base_url: Optional[str] = os.getenv("OPENAI_BASE_URL")

    # 模型名称。OpenAI 的常用选项：
    #   gpt-4o         → 最新全能模型
    #   gpt-4o-mini    → 便宜快速的轻量版
    #   gpt-4-turbo    → 上一代
    # 也支持任何 OpenAI 兼容 API 的模型名
    #
    # v0.5.0 多模型架构（阿里云百炼 DashScope）:
    #   主力: qwen3.6-plus  (多模态 + Function Calling)
    #   轻量: qwen3.6-flash (高频简单指令)
    #   OCR:  qwen3.5-ocr   (专项文字提取)
    model: str = os.getenv("LLM_MODEL", "gpt-4o")

    # ── v0.5.0: 多模型配置 ──────────────────────────────────────────
    # 阿里云百炼 DashScope 模型 ID
    llm_model_plus: str = os.getenv("LLM_MODEL_PLUS", "qwen3.6-plus")
    llm_model_flash: str = os.getenv("LLM_MODEL_FLASH", "qwen3.6-flash")
    llm_model_ocr: str = os.getenv("LLM_MODEL_OCR", "qwen3.5-ocr")
    # 默认使用哪个模型: "auto" | "plus" | "flash"
    llm_routing: str = os.getenv("LLM_ROUTING", "auto")

    # 多模态图片支持（v0.5.0）
    # 图片最大 Base64 编码大小 (MB)，超过此大小降级为元信息
    image_max_base64_mb: int = int(os.getenv("IMAGE_MAX_BASE64_MB", "20"))

    # ── v0.5.0: 工作目录（沙箱白名单） ────────────────────────────────
    # Agent 的文件操作范围。支持:
    #   - 单个目录: WORKSPACE_DIR=~/Desktop
    #   - 多个目录（逗号分隔）: WORKSPACE_DIR=~/Desktop,~/Documents
    #   默认: ~/Desktop（macOS 和 Windows 均适用）
    workspace_dir: str = os.getenv("WORKSPACE_DIR", "")

    # RAG 向量化模型（v0.5.0 Phase 5c）
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "text-embedding-v4")

    # 温度（temperature）：控制回答的创造性 / 确定性
    #   0.0 → 确定性强，每次回答基本一样（适合数学、代码）
    #   1.0 → 创造性高，每次回答可能不同（适合创意写作）
    #   0.1 → 默认推荐值，既不太死板也不太发散
    temperature: float = float(os.getenv("TEMPERATURE", "0.1"))

    # 最大输出 token 数（限制 LLM 单次回复的长度）
    # 1 token ≈ 0.75 个英文单词 ≈ 0.5 个中文字
    max_tokens: int = int(os.getenv("MAX_TOKENS", "4096"))

    # ==================================================================
    # Agent 行为配置（传给 langgraph.prebuilt.create_react_agent）
    # ==================================================================

    # 系统提示词——定义 agent 的角色、行为准则、回答风格
    # 相当于告诉 LLM："你是一个 XX 助手，你要遵守 XX 规则..."
    agent_system_prompt: str = os.getenv(
        "AGENT_SYSTEM_PROMPT",
        "You are a helpful AI assistant. Use tools when needed and reason step by step.",
    )

    # Agent 最大迭代次数（即 LLM → 工具 → LLM 的循环次数上限）
    # 这是安全措施：防止 agent 陷入无限循环（调工具 → 不满意 → 再调 → 再不满意 → ...）
    agent_max_iterations: int = int(os.getenv("AGENT_MAX_ITERATIONS", "25"))

    # 详细模式：设为 true 可以看到 agent 的每一步推理过程
    agent_verbose: bool = os.getenv("AGENT_VERBOSE", "false").lower() in (
        "1", "true", "yes",
    )

    # ==================================================================
    # 日志配置（传给 src/utils/logger.py）
    # ==================================================================
    # DEBUG   → 输出所有调试信息（开发时用）
    # INFO    → 只输出关键信息（默认，平时用）
    # WARNING → 只输出警告和错误（生产环境推荐）
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    # ==================================================================
    # LangSmith 配置（可选的 LLM 调用追踪工具，LangChain 生态的一部分）
    # ==================================================================
    # LangSmith 是 LangChain 官方出的可观测性平台，可以：
    #   - 记录每次 LLM 调用的输入/输出
    #   - 追踪 agent 的每一步推理
    #   - 调试、评估、监控你的 agent
    #
    # 启用方式：在 .env 中设置 LANGSMITH_ENABLED=true 和 LANGSMITH_API_KEY
    langsmith_api_key: Optional[str] = os.getenv("LANGSMITH_API_KEY")
    langsmith_project: str = os.getenv("LANGSMITH_PROJECT", "agent")
    langsmith_enabled: bool = os.getenv("LANGSMITH_ENABLED", "false").lower() in (
        "1", "true", "yes",
    )

    # ==================================================================
    # 扩展字段（如果你有自定义配置，可以用这个字典传递）
    # ==================================================================
    extra: Dict[str, Any] = field(default_factory=dict)

    # ==================================================================
    # 校验方法
    # ==================================================================

    def validate(self, *, require_api_key: bool = True) -> List[str]:
        """检查配置是否完整、合法。

        参数:
            require_api_key: 是否强制要求 OPENAI_API_KEY（默认 True）

        返回:
            错误消息列表。空列表 [] 表示一切正常。
            如果有错误，你应该打印它们并退出程序。

        示例:
            errors = cfg.validate()
            if errors:
                for e in errors:
                    print(f"❌ {e}")
                exit(1)
        """
        issues: List[str] = []

        # 检查 API Key（最重要的检查）
        if require_api_key and not self.openai_api_key:
            issues.append(
                "OPENAI_API_KEY 未设置！请在 .env 文件中写入:\n"
                "  OPENAI_API_KEY=sk-your-key-here"
            )

        # 检查参数范围
        if self.temperature < 0.0 or self.temperature > 2.0:
            issues.append(
                f"TEMPERATURE 必须在 0.0 ~ 2.0 之间，当前值: {self.temperature}"
            )

        if self.max_tokens < 1:
            issues.append(f"MAX_TOKENS 必须 >= 1，当前值: {self.max_tokens}")

        if self.agent_max_iterations < 1:
            issues.append(
                f"AGENT_MAX_ITERATIONS 必须 >= 1，当前值: {self.agent_max_iterations}"
            )

        return issues

    # ==================================================================
    # 工具方法
    # ==================================================================

    def to_llm_kwargs(self, model: Optional[str] = None) -> Dict[str, Any]:
        """把 LLM 配置转换成 ChatOpenAI 能接受的参数字典。

        这个方法会在 AgentRunner._build_llm() 中被调用：
            ChatOpenAI(**cfg.to_llm_kwargs())
            → ChatOpenAI(model="gpt-4o", temperature=0.1, ...)

        v0.5.0: 支持 model 参数覆盖，用于模型路由。
            cfg.to_llm_kwargs(model="qwen3.6-flash")
            → ChatOpenAI(model="qwen3.6-flash", ...)

        返回的字典包含 ChatOpenAI 的核心参数。
        """
        kwargs: Dict[str, Any] = {
            "model": model or self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "api_key": self.openai_api_key,
        }
        # base_url 仅在使用非 OpenAI 官方 API 时才传
        if self.openai_base_url:
            kwargs["base_url"] = self.openai_base_url
        return kwargs

    def get_model_for_routing(self, model_key: str) -> str:
        """根据路由 key 获取模型 ID。

        参数:
            model_key: "auto" | "plus" | "flash" | "ocr"

        返回:
            模型 ID 字符串
        """
        routing_map = {
            "plus": self.llm_model_plus,
            "flash": self.llm_model_flash,
            "ocr": self.llm_model_ocr,
        }
        if model_key in routing_map:
            return routing_map[model_key]
        return self.llm_model_plus  # 默认 Plus

    # ── v0.5.0: 工作目录（沙箱白名单） ──────────────────────────────

    def get_workspace_dirs(self) -> List[str]:
        """获取白名单目录列表。

        直接从环境变量读取（不用 self.workspace_dir，因为 dataclass
        字段在 import 时求值，不会响应运行时的环境变量修改）。

        默认为 ~/Desktop（macOS: /Users/xxx/Desktop, Windows: C:\\Users\\xxx\\Desktop）。

        返回:
            目录路径列表（已展开 ~ 和 $HOME）
        """
        raw = os.getenv("WORKSPACE_DIR", "").strip()
        if not raw:
            raw = str(Path.home() / "Desktop")

        dirs = []
        for part in raw.split(","):
            p = part.strip()
            if p:
                expanded = os.path.expandvars(os.path.expanduser(p))
                dirs.append(expanded)
        return dirs

    def get_workspace_label(self) -> str:
        """获取工作目录的人类可读标签（用于 System Prompt）。

        返回:
            工作目录名称，如 "服装童装"
        """
        dirs = self.get_workspace_dirs()
        if not dirs:
            return "workspace"
        # 取第一个目录的文件夹名
        return Path(dirs[0]).name

    def setup_langsmith(self) -> None:
        """如果启用了 LangSmith 追踪，设置对应的环境变量。

        LangSmith 要求设置这些环境变量才能自动追踪：
          - LANGSMITH_API_KEY   → 你的 LangSmith API Key
          - LANGSMITH_PROJECT   → 项目名称（用于在 LangSmith UI 中分类）
          - LANGSMITH_TRACING   → 设为 "true" 开启追踪
        """
        if not self.langsmith_enabled or not self.langsmith_api_key:
            return
        os.environ.setdefault("LANGSMITH_API_KEY", self.langsmith_api_key)
        os.environ.setdefault("LANGSMITH_PROJECT", self.langsmith_project)
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        os.environ.setdefault("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com")


# ======================================================================
# 全局单例
# ======================================================================
# 单例模式（Singleton）：全局只有一个 Config 实例。
# 第一次调用 get_config() 时创建，之后每次返回同一个。
# ======================================================================

_config: Optional[Config] = None


def get_config() -> Config:
    """获取全局唯一的 Config 对象。

    你可以在任何地方调用它，不需要重复创建:
        from src.utils.config import get_config
        cfg = get_config()
        print(cfg.model)

    等价于:
        cfg = Config()
    但 get_config() 保证全局只有一个实例（节省内存）。
    """
    global _config
    if _config is None:
        _config = Config()
    return _config
