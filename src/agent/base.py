"""Agent 核心 — 可扩展的 Agent 工厂 + 工具注册中心。

═══════════════════════════════════════════════════════════════════════════════
初 学 者 必 读：LangChain / LangGraph 在这个框架中的角色
═══════════════════════════════════════════════════════════════════════════════

整个框架的技术栈从底层到顶层：

  第 1 层 — openai / langchain-openai（API 通信）
      ├── OpenAI 提供 HTTP API（发送请求到 GPT-4o 等模型）
      └── langchain-openai 的 ChatOpenAI 类封装了这套 API，
          让我们用一行代码就能调用大模型，而不用手写 HTTP 请求。

  第 2 层 — LangChain（工具定义 / 消息格式 / Chain 抽象）
      ├── langchain 提供了 "工具" 的标准定义（BaseTool）
      ├── 提供了统一的消息格式（HumanMessage, AIMessage, ToolMessage）
      └── 提供了 Chain/LCEL 管道，可以把多个步骤串成流水线。
          本框架暂时没有直接用到 Chain，但保留了 src/chains/ 目录备用。

  第 3 层 — LangGraph（Agent 的执行引擎）★ 这是最关键的一层 ★
      ├── "Agent" 本质是一个循环：
      │     用户输入 → LLM 思考 → 决定调用工具 → 工具返回结果 → LLM 再思考...
      │     这个循环反复执行，直到 LLM 觉得可以给出最终答案。
      │
      ├── langgraph 把这个循环建模成一个"状态图"（graph）：
      │     - 节点（node）: LLM 节点、工具节点
      │     - 边（edge）:  有结果了 → 回到 LLM；直接回答 → 结束
      │
      └── langgraph.prebuilt.create_react_agent()
          是 LangGraph 提供的"一键创建 ReAct 模式 Agent"的函数。
          你传入 LLM + 工具列表 + 系统提示词，它自动帮你搭好上述循环。

  第 4 层 — 本框架的 AgentRunner（对上述 3 层的封装）
      ├── ToolRegistry: 管理工具（注册 / 查询 / 列表）
      ├── AgentRunner:  组装 LLM + 工具 + 提示词 → 编译成 graph → 运行
      └── run_agent():  一行代码调用的快捷函数

═══════════════════════════════════════════════════════════════════════════════
架 构 流 程 图
═══════════════════════════════════════════════════════════════════════════════

  python main.py "查询天气"
       │
       ▼
  src/main.py → build_runner() → AgentRunner(config, tools)
       │                              │
       │                       _build_llm()  ──→ langchain_openai.ChatOpenAI
       │                       _build_graph() ──→ langgraph.prebuilt.create_react_agent
       │                              │
       ▼                              ▼
  runner.run("查询天气") ──────→ graph.invoke({"messages": [...]})
       │                              │
       │                    ┌─────────┴─────────┐
       │                    │  LLM 思考           │
       │                    │  → 需要调用工具?     │
       │                    │    是: 调工具 → 回到 LLM
       │                    │    否: 输出最终答案   │
       │                    └───────────────────┘
       ▼
  返回最终答案字符串
"""

# ---------------------------------------------------------------------------
# 关于"为什么看不到 langchain 的 import"
# ---------------------------------------------------------------------------
# 你可能注意到文件顶部没有 `import langchain` 或 `from langchain_openai import ...`
# 这是故意为之 —— 称为"延迟加载"（lazy loading）：
#
#   只在真正需要使用 LangChain/LangGraph 的时候才 import（见 _build_llm 和 _build_graph 方法）。
#
# 这样做的好处：
#   ① 启动更快——如果只 import 本模块但不运行 agent，就不会加载那些重量级库
#   ② 更灵活——如果用户想换成别的 LLM（非 OpenAI），可以替换 _build_llm 而不影响其他代码
#   ③ 错误信息友好——如果真的没装 langgraph，会在调用时才报错，并给出安装提示
#
# 对初学者：你可以把 import 移到文件顶部，效果完全一样。两种写法都是对的。

from __future__ import annotations

import json
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Literal,
    Optional,
    Protocol,
    Sequence,
    Union,
)

# 框架内部模块
from src.utils.config import Config, get_config
from src.utils.logger import get_logger
# 记忆模块（Phase 3）—— 让 Agent 能"记住"对话上下文和用户偏好
from src.agent.memory import (
    ThreadManager,
    UserPreferences,
    create_checkpointer,
    get_thread_manager,
    get_user_preferences,
)
# LLM 客户端层（v0.5.0）—— 多模态模型调用与路由
from src.llm import LLMClient, ModelRouter
from src.llm.router import RouterContext


# ======================================================================
# 第 1 部分：工具协议 — 定义"什么是工具"
# ======================================================================
# LangChain 有自己的工具基类：langchain_core.tools.BaseTool
# 任何继承 BaseTool 或加上 @tool 装饰器的函数，都可以被 LLM 调用。
#
# 但我们不想强制所有工具都继承 LangChain 的类——普通 Python 函数也应该能直接用。
# 所以这里用 Python 的 Protocol（协议）来定义一个"鸭子类型"的工具：
# 只要对象有 name、description 属性，并且可以被调用，它就是"工具"。
# ======================================================================

class Tool(Protocol):
    """工具的"协议"——定义了工具最少的接口要求。

    任何满足这个协议的对象都可以作为工具传给 AgentRunner：
    - 有 name 属性（str）：工具名称，LLM 用它来决定调用哪个工具
    - 有 description 属性（str）：工具的功能描述，LLM 读这个来判断该不该用
    - 可以被调用（__call__）：执行工具逻辑，返回结果

    举例——以下这些都是合法的"工具"：
      ① LangChain 的 @tool 装饰的函数
      ② langchain_core.tools.BaseTool 的子类实例
      ③ 任何有 name + description 的普通 Python 对象
    """

    name: str
    description: str

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        ...


# ToolLike = 任何满足 Tool 协议的对象 或 普通可调用对象
# 相当于：tool 可以是任何你塞得进去的东西，只要你保证它能被正常调用
ToolLike = Union[Tool, Callable[..., Any]]


# ======================================================================
# 第 2 部分：工具注册中心（ToolRegistry）
# ======================================================================
# 为什么需要一个注册中心？
# 想象你有 20 个工具——查天气、查股票、发邮件、读文件...
# 你需要一个地方集中管理它们：添加、删除、列表查看。
# ToolRegistry 就是干这个的。
#
# 最终，AgentRunner 会调用 registry.as_list() 拿到所有工具，
# 然后传给 langgraph.prebuilt.create_react_agent(tools=...)
# LangGraph 会把这些工具的定义（名称+描述+参数）发给 LLM，
# LLM 根据用户问题决定是否需要调用工具、调用哪个工具。
# ======================================================================

class ToolRegistry:
    """工具注册中心——统一管理 agent 可用的所有工具。

    核心概念：
    ┌─────────────────────────────────────────────────────┐
    │  ToolRegistry                                      │
    │  ┌──────────┐ ┌──────────┐ ┌──────────┐           │
    │  │ 工具 A    │ │ 工具 B    │ │ 工具 C    │  ...      │
    │  │ 查天气   │ │ 算数学   │ │ 读文件   │           │
    │  └──────────┘ └──────────┘ └──────────┘           │
    │                                                     │
    │  registry.as_list() → [工具A, 工具B, 工具C]         │
    │                     → 传给 LangGraph create_react_agent()
    └─────────────────────────────────────────────────────┘

    注册方式一（作为装饰器）：
        registry = ToolRegistry()

        @registry.register
        def get_weather(city: str) -> str:
            '''获取城市天气。'''
            return f"{city}: 晴天, 22°C"

    注册方式二（直接调用）：
        def my_func(x): ...
        registry.register(my_func, name="my_tool", description="做某事")

    注册方式三（注册 LangChain BaseTool）：
        from langchain_core.tools import tool

        @tool
        def search(query: str) -> str:
            '''搜索互联网。'''
            return ...

        registry.register(search)  # 直接注册 langchain 的 tool
    """

    def __init__(self) -> None:
        # 内部用字典存储工具：{工具名: 工具对象}
        self._tools: Dict[str, ToolLike] = {}
        self._logger = get_logger("agent.tools")

    # ==================================================================
    # 注册与注销
    # ==================================================================

    def register(
        self,
        tool: Optional[ToolLike] = None,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Any:
        """注册一个工具。支持两种调用方式。

        方式一 —— 装饰器（最常用）:
            @registry.register
            def my_tool(x: str) -> str:
                '''工具描述（会自动成为 description）'''
                ...

        方式二 —— 直接调用:
            registry.register(some_function, name="别名", description="描述")
        """
        # 如果 tool 是 None → 说明用户用了 @registry.register(...) 带括号的装饰器写法
        # 此时返回一个包装函数 _decorator，等 @ 语法执行时会调用 _decorator(原函数)
        if tool is None:
            def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
                self._add_tool(fn, name=name, description=description)
                return fn
            return _decorator

        # tool 不为 None → 直接注册
        self._add_tool(tool, name=name, description=description)
        return tool

    def _add_tool(
        self,
        tool: ToolLike,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> None:
        """内部方法：把工具存入字典。

        工具名的优先级:
          1. 显式传入的 name 参数
          2. 工具自身的 name 属性（LangChain BaseTool 有）
          3. 工具的 __name__（普通 Python 函数的函数名）
        """
        # 按优先级取工具名
        tool_name = name or getattr(tool, "name", None) or tool.__name__  # type: ignore[union-attr]

        # 如果同名工具已存在，打印警告（防止意外覆盖）
        if tool_name in self._tools:
            self._logger.warning("⚠️  工具 %r 被覆盖了！检查是否重复注册", tool_name)

        self._tools[tool_name] = tool
        self._logger.debug("✅ 注册工具: %s", tool_name)

    def unregister(self, name: str) -> None:
        """注销（移除）一个工具。"""
        self._tools.pop(name, None)
        self._logger.debug("🗑️  注销工具: %s", name)

    # ==================================================================
    # 查询工具
    # ==================================================================

    def get(self, name: str) -> Optional[ToolLike]:
        """按名称获取单个工具，不存在返回 None。"""
        return self._tools.get(name)

    def list(self) -> List[str]:
        """列出所有已注册工具的名称（按字母排序）。"""
        return sorted(self._tools.keys())

    def as_list(self) -> List[ToolLike]:
        """以列表形式返回所有工具对象。

        这是最重要的方法！
        AgentRunner 调用它，把工具列表传给 LangGraph 的 create_react_agent()。
        等价于: list(self._tools.values())
        """
        return list(self._tools.values())

    # ==================================================================
    # Python 内置协议支持
    # ==================================================================

    def __len__(self) -> int:
        """len(registry) → 返回工具数量"""
        return len(self._tools)

    def __contains__(self, name: str) -> bool:
        """'tool_name' in registry → 检查某工具是否已注册"""
        return name in self._tools

    def __repr__(self) -> str:
        """print(registry) → 友好显示"""
        return f"<ToolRegistry tools={self.list()}>"


# ======================================================================
# 第 3 部分：AgentRunner — 将 LLM + 工具 + 提示词组装成 Agent
# ======================================================================
# 这是整个框架最核心的类。它做了 3 件事：
#
#   ① _build_llm()   → 创建大模型实例（langchain_openai.ChatOpenAI）
#   ② _build_graph() → 创建 Agent 状态图（langgraph.prebuilt.create_react_agent）
#   ③ run()          → 执行 Agent，传入用户消息，获取回复
#
# LangGraph 的 create_react_agent 内部做了什么？
# ┌──────────────────────────────────────────────────────────┐
# │                 ReAct Agent 循环                         │
# │                                                          │
# │   ┌──────────┐     ┌──────────┐     ┌──────────┐        │
# │   │  用户输入  │ ──→ │  LLM 节点 │ ──→ │ 判断     │        │
# │   └──────────┘     └──────────┘     └──────────┘        │
# │                                          │               │
# │                           ┌──────────────┼──────────┐   │
# │                           │ 需要调工具    │ 直接回答  │   │
# │                           ▼              ▼           │   │
# │                      ┌──────────┐   ┌──────────┐     │   │
# │                      │ 工具节点  │   │  结束     │     │   │
# │                      │ 执行工具  │   │ 返回结果  │     │   │
# │                      └──────────┘   └──────────┘     │   │
# │                           │                            │   │
# │                           └──→ 工具结果返回 LLM 节点    │   │
# │                                （循环直到 LLM 决定结束）│   │
# └──────────────────────────────────────────────────────────┘
# ======================================================================

class AgentRunner:
    """高层 Agent 运行器——封装了 LangChain ChatOpenAI + LangGraph ReAct Agent。

    Phase 3 新增记忆能力:
      - Checkpointer: LangGraph 状态持久化 → 同一线程内上下文连续
      - ThreadManager: 多线程对话管理 → 不同话题互不干扰
      - UserPreferences: 自动检测用户偏好 → 跨会话保留

    最简单的用法:
        from src.agent.base import AgentRunner, ToolRegistry

        registry = ToolRegistry()
        # ... 注册你的工具 ...

        runner = AgentRunner(tools=registry)

        # 同一线程内的多轮对话——Agent 会记住上下文:
        runner.chat("我叫小明")     # → "你好小明！"
        runner.chat("我叫什么？")   # → "你叫小明。"  ← 记得！

        # 切换到新线程——上下文隔离:
        runner.chat("帮我查天气", thread_id="weather")
        runner.chat("刚才我们聊什么？", thread_id="main")  # ← 回到 main

    更完整的用法:
        from src.utils.config import Config
        from src.agent.memory import get_thread_manager

        cfg = Config()
        tm = get_thread_manager()
        tm.get("main")  # 初始化默认线程

        runner = AgentRunner(cfg, tools=registry)
        result = runner.run("查询...", stream=True, thread_id="main")
    """

    def __init__(
        self,
        config: Optional[Config] = None,  # 配置对象，不传则用全局配置
        *,
        tools: Optional[Union[ToolRegistry, List[ToolLike]]] = None,
        system_prompt: Optional[str] = None,  # 系统提示词
        # ── Phase 3: 记忆相关参数 ──────────────────────────────────
        checkpointer: Any = None,  # LangGraph Checkpointer 实例
        thread_manager: Optional[ThreadManager] = None,  # 线程管理器
        user_prefs: Optional[UserPreferences] = None,  # 用户偏好
    ) -> None:
        # 加载配置
        self._cfg = config or get_config()
        self._logger = get_logger("agent.runner")

        # 统一工具格式：不管传入 ToolRegistry 还是普通列表，都转成列表
        if isinstance(tools, ToolRegistry):
            self._tools = tools.as_list()
            self._registry = tools  # 保留原始 registry 用于后续查询
        else:
            self._tools = list(tools) if tools else []
            self._registry = None

        # ── Phase 3: 记忆模块 ────────────────────────────────────
        # 线程管理器: 支持多线程对话
        self._thread_mgr = thread_manager or get_thread_manager()
        # 用户偏好: 自动检测 + 持久化
        self._user_prefs = user_prefs or get_user_preferences()
        # Checkpointer: LangGraph 状态持久化
        # 如果外部传入了就用外部的，否则自动创建一个 MemorySaver
        self._checkpointer = checkpointer

        # ── v0.5.0: LLM 客户端与模型路由 ──────────────────────────
        self._llm_client: Optional[LLMClient] = None
        self._model_router = ModelRouter()

        # 系统提示词（即 System Prompt，定义了 agent 的角色和行为）
        # 基础提示词 + 用户偏好注入
        base_prompt = system_prompt or self._cfg.agent_system_prompt
        self._system_prompt = self._build_system_prompt(base_prompt)

        # 以下两个字段采用"懒初始化"——等到真正需要时才创建
        self._llm: Any = None   # LangChain ChatOpenAI 实例
        self._graph: Any = None # LangGraph 编译后的 agent 图

    # ==================================================================
    # _build_system_prompt() — 拼接基础提示词 + 用户偏好
    # ==================================================================
    # 这是 Phase 3 "长期记忆"的关键方法。
    #
    # 为什么要把偏好注入到 System Prompt？
    #   LLM 本身不读文件系统。偏好存在 JSON 里，LLM 并不知道。
    #   只有把偏好写成自然语言，放进 System Prompt，
    #   LLM 才能在每次推理时"看到"并利用它们。
    #
    #   这比"让 LLM 调用工具读取偏好"要好：
    #     ① 零延迟 —— 不需要额外工具调用
    #     ② 不消耗推理轮次 —— 不会占用 ReAct 循环
    #     ③ LLM 天然理解 —— 自然语言比 JSON 更友好

    def _build_system_prompt(self, base_prompt: str) -> str:
        """把基础提示词和用户偏好拼接成完整的 System Prompt。

        参数:
            base_prompt: 基础提示词（来自 DEFAULT_SYSTEM_PROMPT 或 .env）

        返回:
            拼接后的完整提示词
        """
        # 从 UserPreferences 生成偏好文本
        prefs_text = self._user_prefs.to_prompt_text()

        if not prefs_text:
            # 还没有任何偏好 → 只用基础提示词
            return base_prompt

        # 拼接: 基础提示词 + 偏好信息
        # 用两个换行确保 LLM 能区分两个部分
        return base_prompt + prefs_text

    # ==================================================================
    # _build_llm() — 创建大模型实例
    # ==================================================================
    # 这里才真正导入了 langchain_openai！
    # ChatOpenAI 是 langchain-openai 提供的类，封装了 OpenAI API 调用。
    #
    # 它接受这些核心参数（从 config 获取）：
    #   model        — 模型名称，如 "gpt-4o", "gpt-4o-mini"
    #   temperature  — 随机性 0.0（确定）~ 2.0（天马行空）
    #   max_tokens   — 单次回复最大长度
    #   api_key      — OpenAI API 密钥
    #
    # 你也可以换成其他模型提供商：
    #   - Anthropic Claude → 用 langchain_anthropic.ChatAnthropic
    #   - 国产模型           → 用 ChatOpenAI(base_url="https://api.xxx.com/v1")
    # ==================================================================

    def _build_llm(self) -> Any:
        """创建并返回 langchain_openai.ChatOpenAI 实例（懒加载）。

        懒加载 = 只在第一次使用时才 import 和实例化。
        之后再次调用直接返回缓存的结果。
        """
        # 如果已经创建过，直接返回（缓存，避免重复创建）
        if self._llm is not None:
            return self._llm

        # ★★★ 终于见到 langchain_openai 了！ ★★★
        # ChatOpenAI 是对 OpenAI API 的封装，可以像调用函数一样调用大模型
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise ImportError(
                "langchain-openai 未安装。请运行: pip install langchain-openai"
            ) from exc

        # cfg.to_llm_kwargs() 返回 {"model": "...", "temperature": ..., ...}
        self._llm = ChatOpenAI(**self._cfg.to_llm_kwargs())
        self._logger.info(
            "🤖 LLM 初始化完成: model=%s, temperature=%s",
            self._cfg.model,
            self._cfg.temperature,
        )
        return self._llm

    # ==================================================================
    # _build_graph() — 创建 Agent 执行图
    # ==================================================================
    # 这里才真正导入了 langgraph！
    #
    # create_react_agent() 做了什么？
    #   它创建一个"ReAct 模式"的 Agent 状态图：
    #
    #   ReAct = Reasoning（推理）+ Acting（行动）
    #
    #   大模型先"推理"（思考该用什么工具），
    #   然后"行动"（调用工具获取信息），
    #   拿到结果后再次"推理"（信息够了吗？要不要再调工具？），
    #   如此循环，直到它认为可以给出最终答案。
    #
    #   LangGraph 把这个"推理-行动"循环编译成一个有向图：
    #
    #     [START] → [LLM 节点] ──→ [决定: 调工具还是回答]
    #                    ↑              │
    #                    │    ┌─────────┘
    #                    │    ├→ 调工具 → [工具节点] → 回到 LLM
    #                    │    └→ 回答   → [END]
    #                    └────────────────┘
    # ==================================================================

    def _build_graph(self) -> Any:
        """编译并返回 LangGraph Agent 状态图（懒加载）。"""
        if self._graph is not None:
            return self._graph

        # 先确保 LLM 已创建
        llm = self._build_llm()

        # ★★★ 终于见到 langgraph 了！ ★★★
        # create_react_agent 一键创建 ReAct Agent
        try:
            from langgraph.prebuilt import create_react_agent
        except ImportError as exc:
            raise ImportError(
                "langgraph 未安装。请运行: pip install langgraph"
            ) from exc

        # 传入核心参数：
        #   model   — 大模型（上面创建的 ChatOpenAI 实例）
        #   tools   — 工具列表（从 ToolRegistry.as_list() 来的）
        #   prompt  — 系统提示词（定义 agent 的人设和行为规则）
        #
        # Phase 3: 如果配置了 checkpointer，传入它。
        # 有了 checkpointer，LangGraph 会自动在每次 invoke 时:
        #   ① 加载该 thread_id 的历史消息
        #   ② 在历史基础上追加新消息
        #   ③ 保存更新后的状态
        # 这样就实现了"对话记忆"。
        build_kwargs: Dict[str, Any] = {
            "model": llm,
            "tools": self._tools,
            "prompt": self._system_prompt,
        }

        # 延迟创建 checkpointer（如果还没创建的话）
        if self._checkpointer is None:
            try:
                self._checkpointer = create_checkpointer()
            except ImportError:
                # 如果 langgraph-checkpoint 没装，跳过 checkpointer
                # Agent 仍能正常工作，只是没有跨轮记忆
                self._logger.warning(
                    "⚠️  langgraph-checkpoint 未安装，对话记忆功能不可用。"
                    "安装: pip install langgraph-checkpoint"
                )
                self._checkpointer = None

        if self._checkpointer is not None:
            build_kwargs["checkpointer"] = self._checkpointer
            self._logger.info("📝 Checkpointer 已配置，对话记忆已启用")

        self._graph = create_react_agent(**build_kwargs)
        self._logger.info(
            "📊 Agent 图编译完成 (%d 个工具)", len(self._tools)
        )
        return self._graph

    # ==================================================================
    # run() — 运行 Agent
    # ==================================================================

    def run(
        self,
        messages: Union[str, List[Dict[str, Any]]],
        *,
        max_iterations: Optional[int] = None,
        stream: bool = False,
        thread_id: Optional[str] = None,  # 🆕 Phase 3: 对话线程 ID
    ) -> Dict[str, Any]:
        """运行 Agent，传入用户消息，返回最终状态。

        参数:
            messages:
                - 如果传字符串 → 自动包装成 {"role": "user", "content": "..."}
                - 如果传列表   → 必须是 LangChain 的消息格式
                  [{"role": "user", "content": "..."},
                   {"role": "assistant", "content": "..."}]
            max_iterations:
                Agent 最多执行多少轮（LLM→工具→LLM 算多轮）。
                防止 Agent 陷入死循环。默认 15 轮。
            stream:
                False → 一次性返回完整结果
                True  → 逐条输出（像 ChatGPT 那样一个字一个字往外蹦）
            thread_id:
                Phase 3 新增: 对话线程 ID。
                同一个 thread_id 的多次调用会共享上下文（Agent 能"记住"）。
                不传则使用当前活跃线程。

        返回:
            一个字典，包含 "messages" 键，值是完整的对话列表。
            最后一条消息通常就是 Agent 的最终回答。
        """
        # 第一步：确保 graph 已编译
        graph = self._build_graph()

        # 第二步：标准化消息格式——字符串 → LangChain 消息格式
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]

        # 第三步：确定线程 ID
        # 优先级: 显式传入 > 当前活跃线程 > "main"
        if thread_id is None:
            thread_id = self._thread_mgr.current_id  # ThreadManager 保证一定有值

        # 确保线程在 ThreadManager 中已注册
        self._thread_mgr.get(thread_id)

        # 第四步：设置运行时配置
        recursion_limit = max_iterations or self._cfg.agent_max_iterations
        config: Dict[str, Any] = {
            "configurable": {"thread_id": thread_id},  # ★ 关键！同一个 thread_id → 共享上下文
            "recursion_limit": recursion_limit,         # 最大迭代次数
        }

        self._logger.info(
            "🚀 Agent 开始执行 (线程: %s, %d 条消息, 最多 %d 轮迭代)",
            thread_id,
            len(messages),
            recursion_limit,
        )

        # 第五步：执行！
        # 如果配置了 checkpointer:
        #   graph.invoke() 会自动从 checkpointer 加载 thread_id 的历史状态
        #   → 在历史基础上继续推理 → 保存新状态到 checkpointer
        # 如果没有 checkpointer:
        #   thread_id 无实际效果，每次 invoke 都是全新的（和优化前一样）
        if stream:
            return self._stream_run(graph, messages, config)
        else:
            return graph.invoke({"messages": messages}, config=config)

    def _stream_run(
        self,
        graph: Any,
        messages: List[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """流式运行 Agent——边执行边输出，类似 ChatGPT 的逐字输出效果。

        graph.stream() 和 graph.invoke() 的区别：
          - invoke() → 全部执行完，一次性返回
          - stream()  → 每完成一个节点就 yield 一次，可以实时看到进度
        """
        final_state: Dict[str, Any] = {}
        for chunk in graph.stream(
            {"messages": messages},
            config=config,
            stream_mode="values",  # values 模式：输出每一步的完整状态
        ):
            final_state = chunk
            # 每次拿到新状态时，检查是否有新消息
            if "messages" in chunk:
                latest = chunk["messages"][-1]
                # LangChain 消息对象有 .content 属性
                content = getattr(latest, "content", str(latest))
                if content:
                    print(f"[agent] {content}")
        return final_state

    # ==================================================================
    # 便捷方法
    # ==================================================================

    def chat(self, user_input: str, *, thread_id: Optional[str] = None) -> str:
        """快速对话——输入字符串，返回字符串。

        这是最常用的方法，把 run() 的复杂返回结构简化成纯文本。

        Phase 3 新增:
          - 自动使用当前线程（同一线程内上下文连续）
          - 自动检测用户偏好（名字、编辑器等）
          - 更新线程活跃时间和消息计数
          - 自动设置线程描述

        参数:
            user_input: 用户输入的文本
            thread_id:  可选，指定线程 ID。不传则用当前活跃线程。

        返回:
            Agent 的文本回复
        """
        # Step 0: 自动检测用户偏好
        # 在调用 LLM 之前，先扫描用户输入中是否包含偏好信息
        # 如果检测到，会自动保存到 prefs.json
        detected = self._user_prefs.auto_detect(user_input)

        # Step 1: 调用 run()，传入 thread_id
        result = self.run(user_input, thread_id=thread_id)
        messages = result.get("messages", [])

        # Step 2: 更新线程元数据
        tid = thread_id or self._thread_mgr.current_id
        self._thread_mgr.touch(tid)

        # 用第一条用户消息作为线程描述（只设一次）
        if self._thread_mgr.current and self._thread_mgr.current.message_count <= 2:
            self._thread_mgr.set_description(tid, user_input)

        # Step 3: 提取回复文本
        if messages:
            last = messages[-1]
            reply = getattr(last, "content", str(last))
        else:
            reply = str(result)

        # Step 4: 如果检测到新偏好，追加提示
        # 这样用户能知道 Agent 记住了什么
        if detected:
            prefs_hint = "\n\n💡 已记住: " + ", ".join(
                f"{k}={v}" for k, v in detected
            )
            reply += prefs_hint

        return reply

    # ==================================================================
    # 内省（查看 Agent 内部状态）
    # ==================================================================

    @property
    def tools(self) -> List[str]:
        """查看当前 Agent 加载了哪些工具。"""
        if self._registry:
            return self._registry.list()
        names: List[str] = []
        for t in self._tools:
            name = getattr(t, "name", None) or getattr(t, "__name__", "unknown")
            names.append(name)
        return names

    @property
    def graph(self) -> Any:
        """返回编译好的 LangGraph 图（可用于调试或可视化）。"""
        return self._build_graph()

    # ═════════════════════════════════════════════════════════════
    # v0.5.0: LLM 客户端与模型路由
    # ═════════════════════════════════════════════════════════════

    @property
    def llm(self) -> LLMClient:
        """获取全局 LLM 客户端实例（懒加载）。"""
        if self._llm_client is None:
            self._llm_client = LLMClient(self._cfg)
        return self._llm_client

    def route_model(self, user_input: str, has_media: bool = False) -> str:
        """根据用户输入判断应该使用哪个模型。

        返回: "plus" | "flash" | "ocr"
        """
        return self._model_router.judge(
            RouterContext(user_input=user_input, has_media=has_media)
        )


# ======================================================================
# 第 4 部分：一行调用——run_agent()
# ======================================================================

def run_agent(
    prompt: str,
    *,
    tools: Optional[List[ToolLike]] = None,
    config: Optional[Config] = None,
    stream: bool = True,
) -> str:
    """一行代码运行 Agent 的最简方式。

    参数:
        prompt: 用户问题，如 "帮我查一下今天北京的天气"
        tools:  可选的工具列表
        config: 可选的自定义配置
        stream: 是否流式输出

    返回:
        Agent 的文字回复

    示例:
        from src.agent.base import run_agent
        answer = run_agent("1+1等于几？")
        print(answer)
    """
    runner = AgentRunner(config=config, tools=tools)
    return runner.chat(prompt)
