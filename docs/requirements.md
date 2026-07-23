# 个人助手 Agent — 需求说明

> 版本: v0.3.0
> 日期: 2026-07-20
> 状态: Phase 3 实施中

---

## 一、项目目标

构建一个命令行个人助手 Agent，能通过自然语言帮用户完成日常任务：

1. 文件操作（搜索、读取、整理本地文件）
2. 信息查询（时间、天气、系统状态）
3. 文本处理（格式化、摘要、翻译）
4. Shell 命令执行（受控的安全子集）
5. 记住用户偏好，越用越顺手

---

## 二、角色定义

> 你是一个高效、简洁的终端个人助手。你的风格是：少废话、给结果、能动手就不啰嗦。
>
> 行为准则：
> - 用户问什么就做什么，不主动扩展无关话题
> - 操作文件前确认（删除/覆盖等危险操作必须先问）
> - 输出尽量简洁，除非用户要求详细说明
> - 用中文回复，代码/路径除外

---

## 三、分阶段计划

```
Phase 1              Phase 2              Phase 3             Phase 4
[基础工具]      →   [文件系统]       →   [记忆+偏好]    →   [自动化]
 已完成              已完成 ✅            实施中 🔧            待启动
 ────────────────────────────────────────────────────────────────→
```

---

## Phase 1：基础工具（让 Agent 能干活）✅ 已完成

### 功能范围

| 工具 | 做什么 | 优先级 |
|------|--------|--------|
| `get_current_time` | 获取当前日期时间 | P0 ✅ |
| `get_weather` | 查询指定城市天气（模拟数据或免费 API） | P0 ✅ |
| `calculator` | 数学表达式求值 | P0 ✅ |
| `json_format` | JSON 格式化 | P1 ✅ |
| `json_validate` | JSON 格式校验 | P1 ✅ |
| `base64_encode` / `_decode` | Base64 编解码 | P2 ✅ |
| `generate_uuid` | 生成 UUID | P2 ✅ |
| `get_env_var` | 读取环境变量（安全子集） | P2 ✅ |

---

## Phase 2：文件系统操作 🔧 优化中

### 2.1 当前问题诊断

在实际使用中暴露了以下问题（2026-07-20 用户反馈）:

| # | 问题描述 | 根因 | 严重度 |
|---|---------|------|--------|
| 1 | Agent 无法创建文件夹 | 缺少 `create_directory` 工具 | 🔴 阻断 |
| 2 | Agent 无法删除目录 | `delete_file` 故意拦截目录删除，无替代方案 | 🔴 阻断 |
| 3 | `read_file` 遇到目录直接报错 | 没有智能降级——应自动列出目录内容并询问意图 | 🟡 体验差 |
| 4 | 二进制/媒体文件无法处理 | `read_file` 只支持 UTF-8 文本，zip/视频/图片直接抛 UnicodeDecodeError | 🟡 功能缺失 |
| 5 | 路径不存在时无辅助信息 | 不提供模糊匹配候选，用户需自行猜测正确路径 | 🟠 体验差 |
| 6 | 路径歧义时不询问用户 | 如"卢浮宫"可能是文件夹/文件/百科查询，Agent 直接猜测 | 🟠 体验差 |
| 7 | `search_files` 只能搜文件名 | 不能按文件内容搜索 | 🟢 锦上添花 |

### 用户反馈场景还原

**场景 A — 多媒体文件目录无法查看**
```
User: "读取 小p卢浮宫"
Agent: "⚠️ 是目录，请用 list_files"  ← 没有帮助用户缩小范围
期望: 自动列出目录结构，标注各文件类型，引导用户指定具体文件
```

**场景 B — 创建文件夹被拒**
```
User: "在小p卢浮宫文件夹中新建名为'屁总'的文件夹"
Agent: "该操作超出当前工作目录范围，无法执行"  ← 实际是没有创建目录工具
期望: 创建成功或给出明确的功能限制说明
```

**场景 C — 路径歧义未消除**
```
User: 提到"卢浮宫"
当前: Agent 直接猜测
期望: list_files 排查 → 列出候选 → 请用户确认:
  - 📁 小p卢浮宫/ (文件夹)
  - 📄 卢浮宫攻略.md (文件)
  - 还是想查卢浮宫相关百科资料？
```

### 2.2 功能范围 (优化后)

| 工具 | 做什么 | 安全约束 | 状态 |
|------|--------|----------|------|
| `list_files` | 列出目录内容 | 限制在白名单目录内 | ✅ 已有 |
| `search_files` | 按文件名/内容搜索 | 同上 | 🔧 增强中 |
| `read_file` | 读取文件内容 (含智能降级) | 限制文件大小 < 500KB；二进制文件仅返回元信息 | 🔧 增强中 |
| `write_file` | 创建/覆盖文件 | 覆盖前确认；限制在安全目录 | ✅ 已有 |
| `move_file` | 移动/重命名文件 | 源和目标都在安全目录内 | ✅ 已有 |
| `delete_file` | 删除文件/空目录 | 删除前必须确认；非空目录引导用 delete_directory | 🔧 增强中 |
| `create_directory` | 创建目录 (支持递归) | 限制在白名单目录内 | 🆕 新增 |
| `delete_directory` | 删除目录 (多层安全锁) | 默认只删空目录；recursive=True 需用户明确确认 | 🆕 新增 |

### 2.3 read_file 智能降级决策树

```
read_file(path)
├── 路径不存在
│   └── 模糊匹配 → 列候选 → "你是不是想找..."
├── 路径是目录
│   └── 列出内容 + 标注类型 → "你想读取哪个文件?"
├── 路径是文本文件 (< 500KB)
│   └── 正常读取 (保持现有行为)
├── 路径是文本文件但过大 (≥ 500KB)
│   └── 返回前 500 行预览 + 提示文件太大
├── 路径是图片 (.jpg/.png/.gif/.webp/.bmp)
│   └── 返回元信息 (分辨率/格式/大小)
├── 路径是视频 (.mp4/.mov/.avi/.mkv)
│   └── 返回元信息 (格式/大小) + 提示无法播放
├── 路径是压缩包 (.zip/.tar/.gz/.7z)
│   └── 尝试列出包内文件清单
└── 路径是其他二进制
    └── 返回 (类型/大小) + 建议手动打开
```

### 2.4 安全设计

Agent 默认只能在**白名单目录**内操作，防止误删系统文件：

```
~/Desktop/服装童装/           ← Agent 的文件操作范围 (Sandbox 白名单)
├── 小p卢浮宫/
│   ├── 小p卢浮宫.md
│   ├── 小猫带逛卢浮宫.mp4
│   └── 小猫带逛卢浮宫.zip
├── ...其他文件...
```

### 2.5 系统提示词 (文件操作部分)

```text
File operation rules (IMPORTANT — follow these strictly):
1. When a path is AMBIGUOUS (could be a file, folder, or topic),
   DO NOT guess. Instead:
   a. Call list_files to see what exists
   b. Present the user with specific options
   c. Ask the user to confirm before proceeding

2. When read_file encounters a directory:
   The tool will now list its contents automatically.
   Help the user identify which specific file they want.

3. When a path doesn't exist:
   The tool will suggest fuzzy-matched alternatives.
   Relay these suggestions to the user and ask for confirmation.

4. For media files (images/videos/audio/archives):
   The tool returns metadata (type, size, dimensions).
   Tell the user what the file contains and suggest they open it manually.

5. Directory operations:
   - Create: use create_directory
   - Delete empty: use delete_file (handles dirs too now)
   - Delete non-empty: use delete_directory with confirmation

6. Before deleting anything, confirm with the user what will be deleted.
```

### 2.6 完成标准

- [ ] 8 个文件工具全部可用 (原有 6 个 + 新增 2 个)
- [ ] `create_directory` 可创建单层和多层目录
- [ ] `delete_directory` 默认只删空目录，`recursive=True` 删非空
- [ ] `read_file("一个目录")` 返回目录内容概览而非报错
- [ ] `read_file("不存在的文件")` 返回模糊匹配候选
- [ ] `read_file("图片.jpg")` 返回图片元信息而非乱码
- [ ] `read_file("压缩包.zip")` 列出包内文件清单
- [ ] `delete_file("空目录")` 成功删除
- [ ] `delete_file("非空目录")` 引导用户使用 `delete_directory`
- [ ] `search_files("dir", "keyword", search_content=True)` 返回内容匹配
- [ ] 沙箱生效：操作超出白名单目录时被拦截
- [ ] 危险操作（删除/覆盖）有确认机制
- [ ] 系统提示词包含文件操作歧义消除规则

### 2.7 文件与模块

```
src/tools/
├── builtin.py              # 已有：通用工具 (Phase 1, 9 个)
└── filesystem.py           # 🔧 优化中：文件系统工具 (8 个)
    ├── list_files()
    ├── search_files()      # 🔧 增强：支持内容搜索
    ├── read_file()         # 🔧 增强：智能降级
    ├── write_file()
    ├── move_file()
    ├── delete_file()       # 🔧 增强：支持空目录
    ├── create_directory()  # 🆕 新增
    └── delete_directory()  # 🆕 新增

src/utils/
└── sandbox.py              # 已有：安全沙箱（路径白名单校验）
```

### 2.8 后续优化空间

| 优化点 | 说明 |
|--------|------|
| 大文件分片读取 | >1MB 的文件按需分段读 |
| 图片 OCR | 读取图片中的文字 |
| PDF 解析 | 读取 PDF 文件内容 |
| Git 集成 | 查看 diff、提交、查看日志 |
| 文件监控 | 目录变动自动通知 |
| 文件批量操作 | 批量重命名、批量格式转换 |

---

## Phase 3：记忆与偏好 🔧 实施中

### 3.0 原方案的问题 (2026-07-20 评审)

在动手实现之前，先审视了 Phase 3 的原计划，发现以下问题:

| # | 原计划 | 问题 | 修正 |
|---|--------|------|------|
| 1 | 5 个能力平铺并列，没有分优先级 | "对话记忆"是基础设施，其余都依赖它。不分级会让实现无从下手 | 分成 P0 / P1 / P2 三个优先级 |
| 2 | "命令别名"放在 Phase 3 | 别名需要命令路由层（截获用户输入 → 替换为预设命令）。这个机制 Phase 3 还没有，做太早了 | **移到 Phase 4**（自动化的子功能） |
| 3 | 只列了能力清单，没说**怎么实现** | 缺少最核心的技术方案: LangGraph Checkpointer。没有它，对话记忆根本做不了 | 补充技术方案章节 (3.1) |
| 4 | 只存 `prefs.json`，对话记忆没有持久化 | 对话记忆只在 Python 进程内存里，关了程序就没了 | 对话记忆用 LangGraph MemorySaver 在进程内持久化；偏好用 JSON 文件跨进程持久化。两者职责不同 |
| 5 | 缺少**多线程对话**概念 | 用户可能同时聊多个话题（"帮我写代码" + "查旅游攻略"），混在一个对话里会互相干扰 | 加 Thread（对话线程）管理：创建、切换、列表 |
| 6 | 偏好只能手动设置 | 用户不会主动说"把我的默认编辑器设为 vim" | 加 auto-detect（自动检测）：从对话中识别用户习惯 |
| 7 | 没写记忆怎么注入给 Agent | LLM 本身不读文件系统，偏好存在 JSON 里它也不知道 | 明确注入方式：偏好 → System Prompt 注入；对话历史 → LangGraph Checkpointer 自动加载 |

### 3.1 技术方案 — 记忆是怎么工作的

在写代码之前，先理解核心概念。

**为什么当前 Agent "失忆"？**

```
当前（无记忆）:
  User: "我叫小明"
  Agent: "你好小明！"
  User: "我叫什么名字？"  ← 又问一遍
  Agent: "你没有告诉我你的名字。"  ← 忘了！

期望（有记忆）:
  User: "我叫小明"
  Agent: "你好小明！"
  User: "我叫什么名字？"
  Agent: "你叫小明。"  ← 记得！
```

当前每次 `runner.chat()` 都创建一个全新的 `graph.invoke()`，不传历史消息。LangGraph 虽然支持 `thread_id` 参数，但代码里写死了 `"default"` 而且没有配置 Checkpointer，所以状态不会被保存。

**方案：双层记忆**

```
┌─────────────────────────────────────────────────────────┐
│                    Agent 记忆系统                        │
│                                                         │
│  第 1 层: 短期记忆 (Short-term Memory)                   │
│  ┌───────────────────────────────────────────────────┐  │
│  │ LangGraph MemorySaver + thread_id                 │  │
│  │                                                   │  │
│  │ 原理: LangGraph 的 create_react_agent 支持传入     │  │
│  │ checkpointer 参数。配置后，每次 graph.invoke()    │  │
│  │ 时传入相同的 thread_id，LangGraph 会自动:          │  │
│  │   ① 从 checkpointer 加载该线程的历史消息            │  │
│  │   ② 在历史消息基础上继续推理                        │  │
│  │   ③ 把新消息追加保存到 checkpointer                │  │
│  │                                                   │  │
│  │ 生命周期: 程序运行期间（进程重启后丢失）             │  │
│  │ 用途: 同一会话内的连续对话上下文                    │  │
│  └───────────────────────────────────────────────────┘  │
│                                                         │
│  第 2 层: 长期记忆 (Long-term Memory)                    │
│  ┌───────────────────────────────────────────────────┐  │
│  │ UserPreferences → data/prefs.json                 │  │
│  │                                                   │  │
│  │ 原理: 一个 JSON 文件，存储跨会话的用户偏好。        │  │
│  │ 每次 System Prompt 构建时，把偏好注入进去，         │  │
│  │ 这样 LLM 每次推理都能"看到"这些偏好。               │  │
│  │                                                   │  │
│  │ 生命周期: 持久化到磁盘（进程重启后保留）             │  │
│  │ 用途: 用户习惯、常用目录、自定义设置                │  │
│  └───────────────────────────────────────────────────┘  │
│                                                         │
│  第 3 层: 线程管理 (Thread Management)                   │
│  ┌───────────────────────────────────────────────────┐  │
│  │ ThreadManager — 管理多个独立对话线程                │  │
│  │                                                   │  │
│  │ 为什么需要多线程？                                  │  │
│  │ 用户在同一个终端窗口里可能聊多个话题：               │  │
│  │   thread_1: 写 Python 代码                        │  │
│  │   thread_2: 查旅游攻略                             │  │
│  │   thread_3: 整理文件                               │  │
│  │ 混在一个线程里 → LLM 混淆上下文 → 体验很差          │  │
│  │                                                   │  │
│  │ 每个线程有独立的 thread_id →                         │  │
│  │ MemorySaver 为每个线程维护独立的消息历史             │  │
│  └───────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

**数据流（一次完整对话）:**

```
① User 输入 "我叫小明，默认用 vim"
       │
       ▼
② main.py → runner.chat("我叫小明，默认用 vim")
       │
       ├── ThreadManager.get("default")  → config["configurable"]["thread_id"]
       ├── UserPreferences.auto_detect("我叫小明，默认用 vim")  → 检测到 editor
       ├── UserPreferences.inject_to_prompt() → 追加到 System Prompt
       │
       ▼
③ AgentRunner.run(messages, config)
       │
       ├── graph.invoke({"messages": [...]}, config={"configurable": {"thread_id": "..."}})
       │       │
       │       ├── MemorySaver.get(thread_id) → 加载历史消息
       │       ├── LLM 推理（System Prompt 中包含用户偏好）
       │       ├── 工具调用...
       │       ├── 生成回复
       │       └── MemorySaver.put(thread_id, new_state) → 保存新状态
       │
       ▼
④ 返回回复给用户

⑤ 下次对话（即使在同一进程内）→ MemorySaver 自动加载历史 → Agent 记得！
```

### 3.2 功能范围 (优化后)

```
Phase 3 记忆与偏好
├── P0 短期记忆 ── LangGraph MemorySaver + thread_id → 同会话内上下文连续
├── P0 多线程   ── /new /threads /switch → 多个独立对话线程
├── P1 长期偏好 ── data/prefs.json → 自动检测 + 手动设置
└── P2 对话摘要 ── 长对话自动压缩，防止上下文溢出
```

| 能力 | 说明 | 优先级 | 实现方式 |
|------|------|--------|----------|
| 对话记忆 | 同一线程内上下文连续，Agent 记得之前说过的话 | P0 🔴 | LangGraph MemorySaver + thread_id |
| 多线程管理 | `/new` 新建线程、`/threads` 列出、`/switch <id>` 切换 | P0 🔴 | ThreadManager + 内存字典 |
| 用户偏好 | 记住用户设置，重启后保留 | P1 🟡 | `data/prefs.json` + auto-detect |
| 偏好注入 | 偏好自动写入 System Prompt，Agent 无需工具调用即可感知 | P1 🟡 | `build_runner()` 时拼接到 prompt |
| 对话摘要 | 长对话自动压缩，防止超过 LLM 上下文窗口 | P2 🟢 | LangChain 的 `ConversationSummaryMemory` 或手动 trim |
| ~~命令别名~~ | ~~用户设置快捷指令~~ | ~~移出~~ | **移到 Phase 4** |

### 3.3 为什么命令别名移到了 Phase 4

```
命令别名的工作链路:

  User 输入 "d"
    → CLI 层需要截获输入（命令路由）
    → 查别名表: "d" → "cd ~/Downloads && ls -lt | head -10"
    → 替换后交给 Agent 或直接执行

问题: Phase 3 没有"命令路由层"。
- 如果 alias 需要 Agent 来解析 → 每次输入都要先调 LLM → 太慢
- 如果 alias 在 CLI 层解析 → 需要在 main.py 里加一个前置 router

这个 router 和 Phase 4 的"自动化管道"用的是一套机制，
所以把别名放到 Phase 4 和自动化一起做更合理。
```

### 3.4 用户偏好存储

存储位置：`data/prefs.json`

```json
{
  "user_name": "小明",
  "preferred_editor": "vim",
  "preferred_shell": "zsh",
  "language": "zh-CN",
  "work_directories": ["~/projects/agent", "~/Desktop/服装童装"],
  "custom_settings": {
    "default_thread_name": "main"
  },
  "detected_patterns": {
    "greeting_style": "casual",
    "response_length": "concise"
  }
}
```

**字段说明:**

| 字段 | 类型 | 说明 | 谁写入 |
|------|------|------|--------|
| `user_name` | str | 用户的名字 | auto-detect / 手动 |
| `preferred_editor` | str | 默认编辑器 | auto-detect / 手动 |
| `preferred_shell` | str | 默认 Shell | auto-detect |
| `language` | str | 偏好语言 | auto-detect (从用户消息推断) |
| `work_directories` | list | 常用目录 | auto-detect (从文件操作推断) |
| `custom_settings` | dict | 用户手动设置 | 手动 |
| `detected_patterns` | dict | 从对话中学习的模式 | auto-detect |

### 3.5 Auto-Detect（自动检测）机制

```
用户说 "我用 vim 写代码"
  → 正则匹配 "用 (vim|vscode|nano|emacs|...) "
  → 自动设置 preferred_editor = "vim"
  → 提示: "💡 检测到你的编辑器是 vim，已记住。(可随时修改)"

用户说 "帮我看看 ~/projects/myapp 下的文件"
  → 提取路径 "~/projects/myapp"
  → 自动添加到 work_directories

用户说 "我叫张三"
  → 正则匹配 "我叫 (\\S+)"
  → 自动设置 user_name = "张三"
```

**设计原则**: 
- 只检测不会频繁变化的信息（名字、编辑器、常用目录）
- 不检测临时偏好（"今天我想..."）
- 每次检测到都提示用户，让用户知道我们记住了什么

### 3.6 System Prompt 注入

偏好检测到后，怎么让 Agent 用上？答案是**注入到 System Prompt**:

```
原始 System Prompt:
  "You are a CLI personal assistant..."

注入后（build_runner 时自动拼接）:
  "You are a CLI personal assistant...
   
   [用户偏好]
   - 用户名字: 小明
   - 默认编辑器: vim
   - 常用目录: ~/projects/agent, ~/Desktop/服装童装
   - 回复风格: 简洁
   
   请在对话中利用以上偏好信息。例如:
   - 需要编辑文件时，优先建议用 vim
   - 提到文件路径时，优先考虑用户常用目录
   - 用"小明"称呼用户"
```

LLM 读到 System Prompt 里的偏好信息后，**天然就能利用**，不需要任何工具调用。

### 3.7 交互示例

```
>>> python main.py

当前线程: main (0 条历史)
个人助手 Agent | 模型: gpt-4o
输入 /help 查看命令
─────────────────────────────────────────

You > 我叫小明，平时用 vim 写代码

💡 已记住: 名字=小明, 编辑器=vim
Agent > 好的小明！已记住你用 vim。有什么需要帮忙的？

You > 帮我写个 hello.py 保存到 projects 目录

Agent > [用 vim 打开 ~/projects/hello.py，写入代码...]
       ✅ 已创建 ~/projects/hello.py
       (它自动用了 vim，因为 System Prompt 里有这个偏好)

You > /new travel
📝 已创建新线程: travel (ID: travel)

You > 帮我查一下去巴黎的攻略

Agent > [在 travel 线程中搜索巴黎攻略...]
       (这个对话不会和代码线程混淆)

You > /switch main
🔀 已切换到线程: main

You > 刚才我们写到哪了？

Agent > 我们创建了 ~/projects/hello.py，接下来需要...
       (记得！因为 main 线程的历史是独立保存的)

You > /threads
📋 线程列表:
  🔵 main     (5 条消息) — "帮我写个 hello.py..."
  ⚪ travel   (2 条消息) — "帮我查一下去巴黎的攻略"
```

### 3.8 文件与模块

```
src/agent/
├── base.py             # 🔧 修改: AgentRunner 集成 checkpointer + thread_id
└── memory.py           # 🆕 新增: ThreadManager + UserPreferences

data/
└── prefs.json          # 🆕 新增: 用户偏好持久化文件
```

### 3.9 完成标准

- [ ] **P0** 同一线程内 5+ 轮对话，Agent 能记住之前的内容
- [ ] **P0** `/new <name>` 创建新线程，`/threads` 列出，`/switch <id>` 切换
- [ ] **P0** 不同线程之间上下文隔离，互不干扰
- [ ] **P1** 用户偏好自动检测: 名字、编辑器、常用目录
- [ ] **P1** 用户偏好写入 `data/prefs.json`，重启后保留
- [ ] **P1** 偏好注入 System Prompt，Agent 主动利用
- [ ] **P1** Agent 在回复中体现偏好（如用名字称呼用户）
- [ ] **P2** 长对话（>20 轮）不会因上下文溢出而丢失早期信息

### 3.10 后续优化空间

| 优化点 | 说明 | 计划 |
|--------|------|------|
| 对话摘要自动压缩 | 用 LangChain `ConversationSummaryMemory` | Phase 3 P2 |
| SQLite 持久化对话 | MemorySaver → SqliteSaver，进程重启后对话不丢 | Phase 3+ |
| 使用习惯学习 | 高频操作自动建议快捷方式 | Phase 4 |
| 定时提醒 | "下次打开时提醒我..." | Phase 4 |
| 偏好可视化 | 查看/编辑/删除已存储的偏好 | Phase 3+ |

---

## Phase 4：自动化

| 能力 | 说明 |
|------|------|
| 定时任务 | "每天早上 9 点帮我汇总昨天的日志" |
| 批量处理 | "把这 100 张图片全转成 webp" |
| 管道组合 | 多个工具串联：搜索 → 筛选 → 格式化 → 保存 |
| 脚本生成 | 用户描述需求 → Agent 生成 shell 脚本 |
| 通知推送 | 任务完成时终端通知 |

保留扩展空间，细节在 Phase 3 完成后再细化。

---

## 四、完整目录结构

```
AGENT/
├── main.py
├── pyproject.toml
├── requirements.txt
├── .env.example
│
├── src/
│   ├── agent/
│   │   ├── base.py             # AgentRunner + ToolRegistry (已有)
│   │   └── memory.py           # 记忆管理 (Phase 3)
│   │
│   ├── tools/
│   │   ├── builtin.py          # 通用工具 (已有, 9 个)
│   │   ├── filesystem.py       # 文件系统工具 (Phase 2, 8 个)
│   │   └── automation.py       # 自动化工具 (Phase 4)
│   │
│   ├── utils/
│   │   ├── config.py           # 配置管理 (已有)
│   │   ├── logger.py           # 日志 (已有)
│   │   └── sandbox.py          # 安全沙箱 (已有)
│   │
│   └── main.py                 # CLI 入口 (已有)
│
├── data/
│   ├── workspace/              # Agent 文件操作范围 (Phase 2)
│   │   ├── downloads/
│   │   └── output/
│   ├── prefs.json              # 用户偏好 (Phase 3)
│   └── memory/                 # 对话记忆持久化 (Phase 3)
│
├── tests/
│   ├── test_builtin.py
│   ├── test_filesystem.py
│   └── test_memory.py
│
└── docs/
    └── requirements.md         # 本文档
```

---

## 附录：开发约定

- 每完成一个 Phase，对比"完成标准"自检
- 发现不在文档中的优化点，补充到对应 Phase 的"后续优化空间"
- 工具函数的 docstring = LLM 看到的 description，要认真写
