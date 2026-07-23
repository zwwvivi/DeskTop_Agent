"""记忆管理 —— ThreadManager（线程管理）+ UserPreferences（用户偏好）。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读 — 这个模块解决什么问题？
══════════════════════════════════════════════════════════════════════

当前 Agent 有一个致命问题：每次对话都是"失忆"的。

  User: "我叫小明"
  Agent: "你好小明！"
  User: "我叫什么名字？"
  Agent: "你没有告诉我。"  ← 它忘了上一轮说了什么！

原因分析（跟着调用链走一遍就懂了）:

  main.py 的对话循环:
    while True:
        user_input = input("You > ")
        response = runner.chat(user_input)  ← 每次都是独立调用

  AgentRunner.chat():
    def chat(self, user_input):
        result = self.run(user_input)       ← 调用 run()

  AgentRunner.run():
    graph = self._build_graph()
    result = graph.invoke({"messages": [user_input]})  ← ★ 问题在这！
    #                            ^^^^^^^^^^^^^^^^^^^^^
    #                    每次只传了当前这一条消息！
    #                    历史消息没有传进来。
    #                    LLM 根本不知道之前聊了什么。

解决方案 — LangGraph Checkpointer（检查点保存器）:

  LangGraph 内置了一个机制叫 Checkpointer。它的工作原理:

    ① 每次 graph.invoke() 时，传入一个 thread_id（线程ID）
    ② 执行完后，LangGraph 自动把这次对话的完整状态（包括所有消息）保存到 Checkpointer
    ③ 下次用同一个 thread_id 调用时，LangGraph 自动从 Checkpointer 恢复历史状态
    ④ 在历史状态的基础上追加新消息，继续推理

  类比: Checkpointer 就像一个"游戏存档系统"
    - thread_id = 存档槽位
    - Checkpointer = 硬盘
    - 每次对话 = 玩了一段游戏
    - graph.invoke(thread_id="main") = 读取存档 → 继续玩 → 保存存档

══════════════════════════════════════════════════════════════════════
架构设计 — 为什么分两层记忆？
══════════════════════════════════════════════════════════════════════

  ┌─────────────────────────────────────────────────────────┐
  │  第 1 层: 短期记忆 — LangGraph MemorySaver              │
  │  - 保存对话消息历史                                     │
  │  - 生命周期: 进程存活期间                               │
  │  - 自动: LangGraph 自动存取，我们不需要手动管            │
  │  - 用途: 让 Agent 在同一个线程内记住上下文               │
  ├─────────────────────────────────────────────────────────┤
  │  第 2 层: 长期记忆 — UserPreferences (JSON 文件)        │
  │  - 保存跨会话的用户偏好                                 │
  │  - 生命周期: 永久（写入磁盘）                            │
  │  - 手动: 我们通过代码读写 JSON                           │
  │  - 用途: 记住用户名、编辑器、常用目录等                  │
  ├─────────────────────────────────────────────────────────┤
  │  第 3 层: 线程管理 — ThreadManager                      │
  │  - 管理多个独立对话线程                                 │
  │  - 每个线程有独立的 thread_id → 独立的消息历史           │
  │  - 用途: 用户同时聊多个话题，互不干扰                    │
  └─────────────────────────────────────────────────────────┘

  为什么不能把"对话历史"也存到 JSON 文件？
    → 对话消息量太大（一轮可能有几千 token），JSON 文件读写太慢。
    → LangGraph 的 Checkpointer 专门为这个场景优化过（增量保存、快速检索）。
    → 两个工具各司其职: Checkpointer 管"消息流"，JSON 管"用户设置"。

══════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# ── 项目内部模块 ──────────────────────────────────────────────────
from src.utils.logger import get_logger

# ═══════════════════════════════════════════════════════════════════
# 辅助: 定位项目根目录
# ═══════════════════════════════════════════════════════════════════
# 用 __file__（当前文件路径）向上找是项目根目录
# src/agent/memory.py → src/agent/ → src/ → AGENT/
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# ═══════════════════════════════════════════════════════════════════
# 第 1 部分: Checkpointer 工厂
# ═══════════════════════════════════════════════════════════════════

def create_checkpointer(use_sqlite: bool = False) -> Any:
    """创建 LangGraph Checkpointer 实例。

    为什么包一层函数而不是直接在 AgentRunner 里 import？
      ① 如果用户只是 import memory 模块而不运行 Agent，
         不需要加载 langgraph（这是一个比较重的库）。
      ② 如果以后想换成 SqliteSaver（持久化到 SQLite），
         只需要改这一个函数，不用动 AgentRunner。

    当前默认使用 MemorySaver:
      - 基于 Python dict，读写快
      - 进程重启后数据丢失（适合开发阶段）

    v0.5.0: 可选 SqliteSaver（use_sqlite=True）:
      - 进程重启后对话历史保留
      - 存储在 data/checkpoints.db

    返回:
        MemorySaver 或 SqliteSaver 实例
    """
    if use_sqlite:
        try:
            from langgraph.checkpoint.sqlite import SqliteSaver
            db_path = _PROJECT_ROOT / "data" / "checkpoints.db"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            import sqlite3
            conn = sqlite3.connect(str(db_path), check_same_thread=False)
            return SqliteSaver(conn)
        except ImportError:
            # 降级到 MemorySaver
            pass

    try:
        from langgraph.checkpoint.memory import MemorySaver
    except ImportError as exc:
        raise ImportError(
            "langgraph.checkpoint 未安装。请运行: pip install langgraph-checkpoint"
        ) from exc

    return MemorySaver()


# ═══════════════════════════════════════════════════════════════════
# 第 2 部分: 线程管理 (ThreadManager)
# ═══════════════════════════════════════════════════════════════════

@dataclass
class ThreadInfo:
    """一个对话线程的元数据。

    只存储"关于线程的信息"，不存储消息内容。
    消息内容由 LangGraph Checkpointer 管理。

    字段说明:
        thread_id:   线程的唯一标识符，也是 LangGraph 的 thread_id
        name:        用户给线程起的名字（如 "main", "travel"）
        created_at:  线程创建时间
        last_active: 最后活跃时间（用于排序和清理）
        message_count: 估算的消息数量（非精确，用于展示）
        description: 线程的简短描述（从第一条用户消息自动生成）
    """
    thread_id: str
    name: str
    created_at: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.time)
    message_count: int = 0
    description: str = ""


class ThreadManager:
    """线程管理器 — 管理多个独立对话线程。

    为什么需要这个？
      想象你在微信里和三个人同时聊天：
        - 和 A 聊工作
        - 和 B 聊晚饭
        - 和 C 聊旅行
      你不会希望三个对话混在一起吧？

      ThreadManager 就是干这个的——每个"话题"一个线程，
      互不干扰。

    线程 vs 对话:
      - 线程 (Thread) = 一个独立的话题 / 上下文
      - 对话消息 = 线程内的具体内容

    v0.5.0: 线程元数据持久化到 data/threads.json，重启后保留。

    用法:
        tm = ThreadManager()

        # 获取默认线程（首次自动创建）
        main = tm.get("main")

        # 创建新线程
        tm.create("travel")

        # 切换线程
        tm.switch("travel")

        # 列出所有线程
        for t in tm.list():
            print(f"{t.name}: {t.description}")
    """

    def __init__(self) -> None:
        """初始化线程管理器。

        数据结构: self._threads = {thread_id: ThreadInfo}
        用字典是因为: thread_id 是唯一键，O(1) 查找。

        v0.5.0: 从 data/threads.json 加载已有线程数据。
        """
        # 所有线程的注册表: {thread_id: ThreadInfo}
        self._threads: Dict[str, ThreadInfo] = {}

        # 当前活跃线程的 ID
        # 所有 chat() 调用默认使用这个线程
        self._current_id: Optional[str] = None

        self._logger = get_logger("agent.threads")

        # v0.5.0: 持久化路径
        self._storage_path = _PROJECT_ROOT / "data" / "threads.json"
        self._load_threads()

    # ═════════════════════════════════════════════════════════════
    # 线程 CRUD（创建/读取/更新/删除）
    # ═════════════════════════════════════════════════════════════

    def get(self, thread_id: str = "main") -> ThreadInfo:
        """获取或创建一个线程。

        这是最常用的方法。传入 thread_id:
          - 如果线程已存在 → 返回它
          - 如果线程不存在 → 自动创建（默认行为，方便）

        参数:
            thread_id: 线程唯一标识。默认为 "main"。

        返回:
            ThreadInfo 对象。
        """
        if thread_id not in self._threads:
            # 自动创建线程——用户不需要手动"新建"默认线程
            info = ThreadInfo(
                thread_id=thread_id,
                name=thread_id,
                description="(新对话)",
            )
            self._threads[thread_id] = info
            self._logger.info("📝 新建线程: %s", thread_id)
            self._save_threads()

        # 如果还没有设置当前线程，默认设为第一个 get 的线程
        if self._current_id is None:
            self._current_id = thread_id

        return self._threads[thread_id]

    def create(self, name: str) -> ThreadInfo:
        """显式创建一个新线程。

        和 get() 的区别:
          - get("xxx") → 如果 xxx 不存在会自动创建
          - create("xxx") → 如果 xxx 已存在会报错

        这样设计是因为:
          用户说 "/new travel" 是明确要创建新线程
          如果 "travel" 已存在，说明用户可能忘了，应该提醒

        参数:
            name: 线程名称（会被用作 thread_id）

        返回:
            新创建的 ThreadInfo

        异常:
            ValueError: 同名线程已存在
        """
        if name in self._threads:
            raise ValueError(
                f"线程 '{name}' 已存在。用 /switch {name} 切换，"
                f"或用 /threads 查看所有线程。"
            )

        info = ThreadInfo(
            thread_id=name,
            name=name,
            description="(新对话)",
        )
        self._threads[name] = info
        self._current_id = name  # 创建后自动切换
        self._save_threads()
        self._logger.info("📝 新建线程: %s", name)
        return info

    def delete(self, thread_id: str) -> None:
        """删除一个线程。

        安全规则:
          - 不能删除当前活跃的线程（防止误操作）
          - 删除后如果还有其他线程，自动切换到最近活跃的

        参数:
            thread_id: 要删除的线程 ID

        异常:
            ValueError: 尝试删除当前线程或线程不存在
        """
        if thread_id not in self._threads:
            raise ValueError(f"线程 '{thread_id}' 不存在")

        if thread_id == self._current_id:
            raise ValueError(
                f"不能删除当前活跃线程 '{thread_id}'。"
                f"请先 /switch 到其他线程。"
            )

        del self._threads[thread_id]
        self._save_threads()
        self._logger.info("🗑️  删除线程: %s", thread_id)

    # ═════════════════════════════════════════════════════════════
    # 线程切换
    # ═════════════════════════════════════════════════════════════

    def switch(self, thread_id: str) -> ThreadInfo:
        """切换到指定线程。

        切换后，后续所有 chat() 调用都在新线程中进行。
        新线程和旧线程的消息历史完全隔离。

        参数:
            thread_id: 要切换到的线程 ID

        返回:
            切换后的 ThreadInfo

        异常:
            ValueError: 线程不存在
        """
        if thread_id not in self._threads:
            # 列出存在的线程，方便用户选择
            existing = ", ".join(self._threads.keys()) or "(无)"
            raise ValueError(
                f"线程 '{thread_id}' 不存在。\n"
                f"可用线程: {existing}\n"
                f"用 /new {thread_id} 创建新线程。"
            )

        old_id = self._current_id
        self._current_id = thread_id
        self._threads[thread_id].last_active = time.time()
        self._logger.info(
            "🔀 切换线程: %s → %s", old_id, thread_id
        )
        return self._threads[thread_id]

    # ═════════════════════════════════════════════════════════════
    # 查询
    # ═════════════════════════════════════════════════════════════

    @property
    def current(self) -> Optional[ThreadInfo]:
        """当前活跃的线程。"""
        if self._current_id is None:
            return None
        return self._threads.get(self._current_id)

    @property
    def current_id(self) -> str:
        """当前活跃线程的 ID。如果还没有线程，自动创建 "main"。"""
        if self._current_id is None:
            self.get("main")
            self._current_id = "main"
        return self._current_id  # type: ignore[return-value]

    def list(self) -> List[ThreadInfo]:
        """列出所有线程，按最后活跃时间倒序。

        最近聊的排最前面——用户大概率想找最近活跃的线程。
        """
        return sorted(
            self._threads.values(),
            key=lambda t: t.last_active,
            reverse=True,
        )

    def touch(self, thread_id: Optional[str] = None) -> None:
        """更新线程的活跃时间和消息计数。

        每次 chat() 调用后都应该调一下这个方法。
        AgentRunner 会自动调用，用户不需要手动调。

        参数:
            thread_id: 线程 ID。None = 当前线程。
        """
        tid = thread_id or self.current_id
        if tid and tid in self._threads:
            self._threads[tid].last_active = time.time()
            self._threads[tid].message_count += 1

            # 自动更新描述: 第一条有意义的消息作为描述
            if self._threads[tid].message_count <= 2:
                self._threads[tid].description = f"({self._threads[tid].message_count} 条消息)"

    def set_description(self, thread_id: str, text: str) -> None:
        """用对话的第一条用户消息作为线程描述。

        这样在 /threads 列表中，用户能看到每个线程在聊什么。
        """
        if thread_id in self._threads:
            # 截断描述到 30 个字符，加省略号
            short = text[:30] + ("..." if len(text) > 30 else "")
            self._threads[thread_id].description = short
            self._save_threads()

    # ═════════════════════════════════════════════════════════════
    # v0.5.0: 线程持久化
    # ═════════════════════════════════════════════════════════════

    def _save_threads(self) -> None:
        """将线程元数据保存到 data/threads.json。

        JSON 结构:
          {
            "current_id": "main",
            "threads": {
              "main": {"name": "main", "created_at": 1.2, ...},
              ...
            }
          }
        """
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "current_id": self._current_id,
                "threads": {
                    tid: {
                        "name": t.name,
                        "created_at": t.created_at,
                        "last_active": t.last_active,
                        "message_count": t.message_count,
                        "description": t.description,
                    }
                    for tid, t in self._threads.items()
                },
            }
            # 原子写入
            tmp = self._storage_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(str(tmp), str(self._storage_path))
        except OSError as exc:
            self._logger.warning("⚠️  保存线程数据失败: %s", exc)

    def _load_threads(self) -> None:
        """从 data/threads.json 加载线程数据。"""
        if not self._storage_path.exists():
            return

        try:
            text = self._storage_path.read_text(encoding="utf-8")
            data = json.loads(text)
        except (json.JSONDecodeError, OSError) as exc:
            self._logger.warning("⚠️  线程数据文件损坏，使用空状态: %s", exc)
            return

        # 恢复线程
        threads_data = data.get("threads", {})
        for tid, td in threads_data.items():
            self._threads[tid] = ThreadInfo(
                thread_id=tid,
                name=td.get("name", tid),
                created_at=td.get("created_at", time.time()),
                last_active=td.get("last_active", time.time()),
                message_count=td.get("message_count", 0),
                description=td.get("description", ""),
            )

        # 恢复当前线程
        self._current_id = data.get("current_id")
        if self._current_id not in self._threads and self._threads:
            self._current_id = next(iter(self._threads))

        if self._threads:
            self._logger.info("📋 已加载 %d 个线程 (当前: %s)", len(self._threads), self._current_id)


# ═══════════════════════════════════════════════════════════════════
# 第 3 部分: 用户偏好 (UserPreferences)
# ═══════════════════════════════════════════════════════════════════

# ── Auto-Detect 规则表 ───────────────────────────────────────────
# 每条规则是一个 (正则表达式, 偏好key, 提取函数) 三元组
#
# 正则表达式: 从用户消息中匹配模式
# 偏好 key:   对应 prefs.json 中的字段路径（用 "." 分隔嵌套）
# 提取函数:   从正则的 match 对象中提取值
#
# 为什么用规则表而不是 AI 提取？
#   ① 规则是确定性的——同样的输入永远出同样的结果，可预测
#   ② 规则不消耗 token——不额外调 LLM
#   ③ 规则可以离线修改——添加新规则不需要重训模型
#   ④ 对于"名字/编辑器/目录"这类信息，正则完全够用

# ── 关于名字匹配的正则 ───────────────────────────────────────────
# 为什么用 [一-鿿a-zA-Z0-9]+ 而不用 \S+？
#   \S 在 Python 的 re 模块中（带 Unicode 支持）会匹配中文标点如 ，。！？等
#   这会导致从 "我叫小明，平时用 vim" 中提取出 "小明，平时用"
#   [一-鿿a-zA-Z0-9] 只匹配中文字符 + 英文字母 + 数字，
#   遇到标点符号自动停止 → 正确提取 "小明"
_NAME_CHARS = r"[一-鿿a-zA-Z0-9]"

# 名字尾部常见的语气词/后缀，提取名字时需要去掉
# "喊我老王就好" → 正则会提取 "老王就好" → _clean_name 去掉 "就好" → "老王"
_NAME_NOISE = ("就好", "吧", "哦", "嘛", "哈", "呀", "啊", "呢", "的", "啦", "哟")


def _clean_name(raw: str) -> str:
    """从正则提取的原始字符串中清理出干净的名字。

    去掉尾部常见的语气词/后缀。
    例如: "老王就好" → "老王", "小明吧" → "小明"
    """
    name = raw.strip()
    for noise in _NAME_NOISE:
        if name.endswith(noise) and len(name) > len(noise):
            name = name[:-len(noise)]
            break  # 只去掉最尾部的一个语气词
    return name.strip()

_AUTO_DETECT_RULES: List[Tuple[str, str, Callable]] = [
    # ── 用户名字 ──────────────────────────────────────────────
    # "我叫小明" / "我是张三" / "叫我小李"
    ("我叫\\s*(" + _NAME_CHARS + "{1,10})",
     "user_name",
     lambda m: _clean_name(m.group(1))),
    ("(?:叫我|喊我|称我)\\s*(" + _NAME_CHARS + "{1,10})",
     "user_name",
     lambda m: _clean_name(m.group(1))),
    ("我是\\s*(" + _NAME_CHARS + "{1,10})",
     "user_name",
     lambda m: _clean_name(m.group(1))),

    # ── 编辑器 ────────────────────────────────────────────────
    # "我用 vim 写代码" / "默认编辑器是 vscode"
    (r"(?:用|使用|默认编辑器[是為])\s*(vim|nvim|neovim|vscode|vs\s*code|nano|emacs|sublime|idea|pycharm|notepad\+\+|atom)",
     "preferred_editor",
     lambda m: m.group(1).lower().replace(" ", "-")),

    # ── Shell ─────────────────────────────────────────────────
    # "我用 zsh" / "shell 是 bash"
    (r"(?:shell|终端)\s*(?:是|用|使用)?\s*(zsh|bash|fish|powershell|cmd|sh)",
     "preferred_shell",
     lambda m: m.group(1).lower()),

    # ── 语言 ──────────────────────────────────────────────────
    # "用中文回复" / "用英文"
    (r"(?:用|使用|说|讲|回复[语用]?)\s*(中文|英文|日语|韩语|法语|德语|西班牙语)",
     "language",
     lambda m: {"中文": "zh-CN", "英文": "en-US", "日语": "ja-JP",
                "韩语": "ko-KR", "法语": "fr-FR", "德语": "de-DE",
                "西班牙语": "es-ES"}.get(m.group(1), m.group(1))),

    # ── 回复风格 ──────────────────────────────────────────────
    (r"(?:回复)?(?:尽量|要|请)?\s*(简洁|简短|简练|简单)(?:点|些|一点)?",
     "detected_patterns.response_length",
     lambda m: "concise"),
    (r"(?:回复)?(?:尽量|要|请)?\s*(详细|详尽|具体|细致)(?:点|些|一点)?",
     "detected_patterns.response_length",
     lambda m: "detailed"),
]


@dataclass
class UserPreferences:
    """用户偏好管理器。

    设计思路:
      - 用 JSON 文件存储（人类可读、容易调试）
      - 不存敏感信息（API Key 之类的不放这里）
      - 自动检测 + 手动设置两种方式
      - 变更即时写入磁盘（防止程序崩溃丢数据）

    JSON 结构:
      {
        "user_name": "小明",           ← 用户的名字
        "preferred_editor": "vim",     ← 默认编辑器
        "preferred_shell": "zsh",      ← 默认 Shell
        "language": "zh-CN",           ← 偏好语言
        "work_directories": [...],     ← 常用目录列表
        "custom_settings": {...},      ← 用户手动设置
        "detected_patterns": {...}     ← 自动检测的模式
      }

    用法:
        prefs = UserPreferences()

        # 自动检测
        detected = prefs.auto_detect("我叫小明，平时用 vim")
        for key, value in detected:
            print(f"检测到: {key} = {value}")

        # 手动设置
        prefs.set("preferred_editor", "vscode")

        # 注入到 System Prompt
        prompt_suffix = prefs.to_prompt_text()
    """

    def __init__(self, prefs_path: Optional[Path] = None) -> None:
        """初始化偏好管理器。

        参数:
            prefs_path: 偏好文件路径。默认 data/prefs.json。
        """
        if prefs_path is None:
            prefs_path = _PROJECT_ROOT / "data" / "prefs.json"

        self._path = prefs_path
        self._logger = get_logger("agent.prefs")

        # 加载已有偏好（如果文件存在）
        self._data: Dict[str, Any] = {}
        self._load()

    # ═════════════════════════════════════════════════════════════
    # 读取
    # ═════════════════════════════════════════════════════════════

    def get(self, key: str, default: Any = None) -> Any:
        """读取一个偏好值。

        支持点号分隔的嵌套 key，如 "detected_patterns.response_length"。
        """
        keys = key.split(".")
        node = self._data
        for k in keys[:-1]:
            if not isinstance(node, dict):
                return default
            node = node.get(k, {})
        return node.get(keys[-1], default) if isinstance(node, dict) else default

    def all(self) -> Dict[str, Any]:
        """返回所有偏好（浅拷贝，防止外部意外修改）。"""
        return dict(self._data)

    # ═════════════════════════════════════════════════════════════
    # 写入
    # ═════════════════════════════════════════════════════════════

    def set(self, key: str, value: Any) -> None:
        """设置一个偏好值，立即写入磁盘。

        为什么立即写入而不是等程序退出？
          如果程序崩溃，还没来得及保存的数据就丢了。
          偏好数据很小（几百字节），即时写入对性能几乎无影响。
        """
        keys = key.split(".")
        node = self._data
        for k in keys[:-1]:
            if k not in node:
                node[k] = {}
            node = node[k]
        node[keys[-1]] = value
        self._save()

    def remove(self, key: str) -> None:
        """删除一个偏好值。"""
        keys = key.split(".")
        node = self._data
        for k in keys[:-1]:
            if k not in node:
                return
            node = node[k]
        if isinstance(node, dict) and keys[-1] in node:
            del node[keys[-1]]
            self._save()

    # ═════════════════════════════════════════════════════════════
    # 自动检测
    # ═════════════════════════════════════════════════════════════

    def auto_detect(self, user_input: str) -> List[Tuple[str, Any]]:
        """从用户消息中自动检测偏好。

        遍历所有规则，找到匹配的就提取值并保存。

        参数:
            user_input: 用户刚输入的文本。

        返回:
            检测到的偏好列表 [(key, value), ...]。
            调用方可以用这个列表来提示用户。

        示例:
            >>> prefs.auto_detect("我叫小明，平时用 vim 写代码")
            [("user_name", "小明"), ("preferred_editor", "vim")]
        """
        detected: List[Tuple[str, Any]] = []

        for pattern, key, extractor in _AUTO_DETECT_RULES:
            match = re.search(pattern, user_input, re.IGNORECASE)
            if not match:
                continue

            # 提取值
            try:
                value = extractor(match)
            except Exception:
                continue

            if value is None:
                continue

            # 检查是否和已有值相同（避免重复提示）
            old_value = self.get(key)
            if old_value == value:
                continue

            # 保存
            self.set(key, value)
            detected.append((key, value))
            self._logger.info("💡 自动检测偏好: %s = %s", key, value)

        # ── 额外检测: 常用目录 ─────────────────────────────────
        # 如果用户提到了一个路径，自动添加到 work_directories
        # 正则: ~/xxx 或 /Users/xxx 或 ./xxx
        dir_match = re.search(
            r"(~/\S+|/Users/\S+|/home/\S+)",
            user_input,
        )
        if dir_match:
            dir_path = dir_match.group(1)
            dirs: List[str] = self.get("work_directories", [])
            if dir_path not in dirs:
                dirs.append(dir_path)
                # 保留最近 10 个目录
                if len(dirs) > 10:
                    dirs = dirs[-10:]
                self.set("work_directories", dirs)
                detected.append(("work_directories", dir_path))
                self._logger.info("💡 自动检测常用目录: %s", dir_path)

        return detected

    # ═════════════════════════════════════════════════════════════
    # System Prompt 注入
    # ═════════════════════════════════════════════════════════════

    def to_prompt_text(self) -> str:
        """将偏好信息转换为可注入 System Prompt 的文本。

        这是"第 2 层长期记忆"的关键方法。
        它把 JSON 里的偏好转换成 LLM 能理解的纯文本，
        然后拼接到 System Prompt 后面。

        返回:
            偏好信息的文本描述。如果没有设置任何偏好则返回空字符串。

        设计原则:
          ① 只输出有值的字段（不输出空模板，节省 token）
          ② 输出自然语言而非 JSON（LLM 对自然语言理解更好）
          ③ 附带使用示例（引导 LLM 如何利用偏好）
        """
        parts: List[str] = []

        # 用户基础信息
        name = self.get("user_name")
        if name:
            parts.append(f"- 用户名字: {name}")

        editor = self.get("preferred_editor")
        if editor:
            parts.append(f"- 默认编辑器: {editor}")

        shell = self.get("preferred_shell")
        if shell:
            parts.append(f"- 默认 Shell: {shell}")

        lang = self.get("language")
        if lang:
            parts.append(f"- 偏好语言: {lang}")

        dirs = self.get("work_directories", [])
        if dirs:
            parts.append(f"- 常用目录: {', '.join(dirs[:5])}")

        style = self.get("detected_patterns.response_length")
        if style:
            style_map = {"concise": "简洁", "detailed": "详细"}
            parts.append(f"- 回复风格: {style_map.get(style, style)}")

        # 自定义设置
        custom = self.get("custom_settings", {})
        if custom:
            for k, v in custom.items():
                parts.append(f"- {k}: {v}")

        if not parts:
            return ""

        # 构建完整的偏好注入文本
        return (
            "\n\n[用户偏好 — 以下信息从历史对话中自动检测或用户手动设置]\n"
            + "\n".join(parts)
            + "\n\n请在对话中利用以上偏好信息。例如:\n"
        ) + (
            "  - 称呼用户的名字（如果已知）\n"
            if name else ""
        ) + (
            "  - 需要编辑文件时，优先建议用用户偏好的编辑器\n"
            if editor else ""
        ) + (
            "  - 提到文件路径时，优先考虑用户的常用目录\n"
            if dirs else ""
        ) + (
            "  - 回复保持用户偏好的风格（简洁/详细）"
            if style else ""
        )

    # ═════════════════════════════════════════════════════════════
    # 文件 I/O
    # ═════════════════════════════════════════════════════════════

    def _load(self) -> None:
        """从 JSON 文件加载偏好。

        文件不存在时不报错——首次运行没有 prefs.json 是正常情况。
        JSON 解析失败时也不崩溃——坏了的文件可以被覆盖。
        """
        if not self._path.exists():
            self._logger.debug("偏好文件不存在，使用空配置: %s", self._path)
            return

        try:
            text = self._path.read_text(encoding="utf-8")
            self._data = json.loads(text)
            self._logger.debug("已加载偏好: %d 个字段", len(self._data))
        except (json.JSONDecodeError, OSError) as exc:
            # 文件损坏 → 警告但不崩溃 → 下次写入会覆盖
            self._logger.warning("⚠️  偏好文件损坏，使用空配置: %s", exc)
            self._data = {}

    def _save(self) -> None:
        """把偏好写入 JSON 文件。

        步骤:
          ① 确保父目录存在（data/ 目录可能还没创建）
          ② 写入临时文件（防止写入过程中崩溃导致文件损坏）
          ③ 原子重命名（临时文件 → 正式文件）
        """
        try:
            # 确保目录存在
            self._path.parent.mkdir(parents=True, exist_ok=True)

            # 写入临时文件 + 原子重命名
            # 为什么用临时文件？
            #   如果直接在原文件上写，写到一半崩溃了，文件就坏了。
            #   先写临时文件，写完再改名，保证要么全成功、要么全不变。
            tmp_path = self._path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            # os.replace 是原子操作（在 Unix 上）
            # 如果目标存在，直接替换；如果不存在，创建
            os.replace(str(tmp_path), str(self._path))
        except OSError as exc:
            self._logger.error("❌ 保存偏好失败: %s", exc)


# ═══════════════════════════════════════════════════════════════════
# 第 4 部分: 全局单例
# ═══════════════════════════════════════════════════════════════════
# 为什么用单例？
#   ThreadManager 和 UserPreferences 在整个程序中应该各只有一份。
#   如果 main.py 创建了一个 ThreadManager，AgentRunner 又创建了一个，
#   两个实例的线程数据不同步，就会出 bug。
#
#   单例 = 全局唯一实例，谁调用 get_xxx() 拿到的都是同一个。

_thread_manager: Optional[ThreadManager] = None
_user_preferences: Optional[UserPreferences] = None


def get_thread_manager() -> ThreadManager:
    """获取全局唯一的 ThreadManager 实例。"""
    global _thread_manager
    if _thread_manager is None:
        _thread_manager = ThreadManager()
    return _thread_manager


def get_user_preferences() -> UserPreferences:
    """获取全局唯一的 UserPreferences 实例。"""
    global _user_preferences
    if _user_preferences is None:
        _user_preferences = UserPreferences()
    return _user_preferences
