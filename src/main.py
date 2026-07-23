"""AGENT —— 个人助手入口（CLI 模式）。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读
══════════════════════════════════════════════════════════════════════

这个文件负责两件事:
  1. 组装 Agent —— build_runner() 把 LLM + 工具 + 提示词拼在一起
  2. 命令行界面 —— main() 提供交互模式 / 单次模式 / 线程管理

启动流程:
  python main.py
    → main() 被调用
      → build_runner() 组装 Agent
        → Config()           从 .env 读取配置（API Key、模型名等）
        → ToolRegistry()     创建工具注册中心
        → 注册 Phase 1 工具  基础工具（时间、天气、计算器等 9 个）
        → 注册 Phase 2 工具  文件系统工具（读写删查移动 创建/删除目录 8 个）
        → AgentRunner()      创建 Agent 运行器
            ├→ _build_llm()          langchain_openai.ChatOpenAI
            ├→ _build_system_prompt() 注入用户偏好（Phase 3）
            └→ _build_graph()        langgraph.prebuilt.create_react_agent
                                      + MemorySaver checkpointer（Phase 3）
      → 交互循环 / 单次执行
        ├→ /new /threads /switch /prefs  线程管理命令（Phase 3）
        └→ 自动检测偏好 + 对话记忆

══════════════════════════════════════════════════════════════════════
建议阅读顺序（新手按这个顺序看代码）
══════════════════════════════════════════════════════════════════════

  ① src/tools/builtin.py      ← Phase 1：基础工具 9 个
  ② src/tools/filesystem.py   ← Phase 2：文件系统工具 8 个 (v0.2.0)
  ③ src/utils/sandbox.py      ← 安全沙箱（限制文件操作范围）
  ④ src/utils/config.py       ← 配置怎么加载、有哪些参数
  ⑤ src/agent/memory.py       ← Phase 3：记忆模块（线程+偏好）
  ⑥ src/agent/base.py         ← Agent 的核心引擎（最重要）
  ⑦ src/main.py（本文件）      ← 所有零件怎么组装到一起
  ⑧ tests/                    ← 测试代码
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

# ── 框架内部模块 ──────────────────────────────────────────────────
# 这些 import 把各个"零件"拿进来，在 build_runner() 里组装
from src.agent.base import AgentRunner, ToolRegistry
from src.utils.config import get_config

# Phase 3：记忆模块 —— 让 Agent 能记住对话和用户偏好
from src.agent.memory import (
    get_thread_manager,
    get_user_preferences,
)

# Phase 1：基础工具（9 个）—— 让 Agent 能查时间、天气、计算等
from src.tools.builtin import (
    get_current_time,   # 获取当前时间
    get_weather,        # 查询天气（模拟数据，10 个城市）
    calculator,         # 安全计算器（防代码注入）
    json_validate,      # JSON 格式校验
    json_format,        # JSON 格式化美化
    get_env_var,        # 读取环境变量（安全子集）
    base64_encode,      # Base64 编码
    base64_decode,      # Base64 解码
    generate_uuid,      # 生成 UUID（全局唯一 ID）
)

# Phase 2：文件系统工具（8 个）—— 让 Agent 能操作本地文件
from src.tools.filesystem import (
    list_files,         # 列出目录内容
    search_files,       # 按文件名/内容搜索
    read_file,          # 读取文件内容（含智能路由 M-04 🆕 v0.4.0）
    write_file,         # 创建/覆盖文件
    move_file,          # 移动/重命名文件
    delete_file,        # 删除文件/空目录
    create_directory,   # 创建目录（支持递归）
    delete_directory,   # 删除目录（多层安全锁）
)

# Phase 5：媒体分析工具（4 个）—— 让 Agent 能"看懂"图片和文档内容 🔧 v0.5.0
from src.tools.media import (
    inspect_image,       # 图片 Base64 编码（供多模态 LLM 理解）
    read_pdf,            # PDF 文本提取（结构化分页输出）
    read_document,       # Office 文档读取（.docx/.xlsx/.pptx）
    chat_with_image,     # 🆕 多模态 LLM 图片理解（v0.5.0 核心）
)

# Phase 4：文档创建工具（5 个）—— 让 Agent 能生成 Office 文档 🆕 v0.4.0
from src.tools.documents import (
    create_docx,              # 创建 Word 文档
    create_xlsx,              # 创建 Excel 表格
    create_pdf,               # 创建 PDF 文档
    create_pptx,              # 创建 PPT 演示文稿
    convert_markdown_to_docx, # Markdown 转 Word
)

# Phase 4：系统集成工具（4 个）—— 让 Agent 能操作操作系统 🔧 v0.5.0
from src.tools.system import (
    open_file,          # 用默认应用打开文件
    open_folder,        # 在文件管理器中打开目录
    reveal_in_finder,   # 在 Finder 中选中文件
    pandoc_convert,     # 🆕 Pandoc 文档格式转换（docx/md/pdf/html 互转）
)

# Phase 4：文件夹整理工具（3 个）—— 让 Agent 能批量分析和汇总 🆕 v0.4.0
from src.tools.folder import (
    analyze_folder,          # 文件夹结构分析
    extract_folder_content,  # 文件夹内容批量提取
    generate_folder_report,  # 一键生成总结报告
)

# Phase 5：语义搜索工具（1 个）—— 基于 LLM 理解的内容搜索 🆕 v0.5.0
from src.tools.search import (
    search_by_content,      # LLM 语义搜索（按内容描述匹配文件）
)

# Phase 5：文本处理工具（5 个）—— 确定性任务用纯 Python，零 token 🆕 v0.5.0
from src.tools.text_clean import (
    clean_text,             # 文本清洗（去重/去空行/统一标点/中英间距）
    split_paragraphs,       # 智能分段（按语义边界拆分长文本）
    deduplicate_lines,      # 文本去重（精确匹配 + 相似匹配）
    convert_format,         # 格式互转（md→plain / plain→md / table→csv）
    merge_files,            # 批量合并（排序/过滤/自定义分隔符）
)


# ═══════════════════════════════════════════════════════════════════
# 系统提示词 —— 定义了 Agent 的"人格"和行为规则
# ═══════════════════════════════════════════════════════════════════
# 这段文字会作为 System Prompt 发给 LLM，
# 告诉它"你是谁"、"你应该怎么回答问题"、"有什么规则要遵守"。
#
# 当前使用英文提示词，因为 qwen-plus 对英文指令的工具调用更稳定。
# 如果你换用 GPT-4o 等更强模型，可以改回中文提示词。

DEFAULT_SYSTEM_PROMPT = """\
You are a CLI personal assistant with MULTIMODAL capabilities (v0.5.0).
Be concise, direct, and helpful.

Core Capabilities (v0.5.0):
- You can SEE and UNDERSTAND images via chat_with_image tool.
- You can read and comprehend PDF/Word/Excel/PPT documents.
- You can create Office documents (Word/Excel/PDF/PPT).
- You can search files by content semantics, not just keywords.
- You have persistent memory across sessions.

Rules:
- Answer in Chinese. Keep it short and to the point.
- When the user asks something that needs a tool, call the tool directly.
- For file operations: the working directory is your Desktop ({workspace_label}).
  Use relative paths like "." for the root, or "subfolder/file.txt".
  Do NOT add any prefix. "." means the Desktop root.
- Always confirm before deleting or overwriting files.
- If you don't know something, say so honestly. Do not make things up.

HARD CONSTRAINTS — these override everything else. Follow strictly:
A. Image editing requests (crop/retouch/change text/remove background etc.):
   → REFUSE. Reply with: "我无法直接修改图片内容，你可以使用电脑本地已安装的修图软件进行编辑，推荐工具：Photoshop、美图秀秀 PC 版、系统自带画图工具。"
   → Do NOT generate tutorials, do NOT attempt online processing.
B. Text content modification requests (delete sentences/rewrite/change wording/
   alter meaning): → REFUSE. Reply with: "我不能直接修改文档内的文字内容（删除/改写句子、调整原文表述均不支持），你可以使用电脑已安装的 Word/WPS 文字软件自行编辑修改。"
   → Do NOT edit, rewrite, or alter semantic content of any document.
C. Document FORMAT-ONLY requests (merge docs, adjust layout, fix line breaks,
   normalize headings, add table of contents, paginate): → ALLOWED.
   When doing format-only work, you MUST read and follow the formatting spec
   at src/prompts/formatting_spec.md. Key principles:
   - NEVER add, delete, or rewrite any original text/data/opinions.
   - Only adjust structure: paragraphs, headings, lists, spacing, TOC, pages.
   - Output must include [目录] at the top and [文档说明] at the end.

File operation rules (IMPORTANT — follow these strictly):
1. When a path is AMBIGUOUS (could be a file, folder, or topic),
   DO NOT guess. Instead:
   a. Call list_files first to see what exists
   b. Present the user with specific options
   c. Ask the user to confirm before proceeding

2. read_file now handles all files intelligently (v0.5.0 M-04 routing):
   - Text files → returns content directly
   - Directories → lists contents automatically
   - Images → returns Base64 encoding for multimodal LLM understanding
   - PDFs → structured text extraction with page markers
   - Office docs → structured extraction with heading levels preserved
   Just call read_file as usual — routing is transparent.

3. When a path doesn't exist, the tool will suggest fuzzy-matched alternatives.
   Relay these suggestions to the user and ask for confirmation.

4. ★ NEW v0.5.0: For image understanding, use chat_with_image(image_path, question).
   This sends the image to a multimodal LLM that can actually "see" and describe
   what's in the picture. Use this when the user asks:
   - "这张截图/图片里有什么/讲了什么？"
   - "分析/描述这张图片"
   - "图片里有粉色裙子吗？"
   - "提取这张表格/图片里的数据"
   The LLM sees the actual image — no need for color analysis tools.

IMPORTANT — text processing pipeline (v0.5.0):
  Use DETERMINISTIC tools for mechanical work (zero token waste):
  - clean_text: remove blank lines, normalize punctuation, add CJK spacing
  - split_paragraphs: break long walls of text at logical boundaries
  - deduplicate_lines: remove duplicate paragraphs (exact or similar)
  - convert_format: md→plain, plain→md, table→csv
  - merge_files: batch merge with sorting, filtering, custom separators
  - pandoc_convert: docx↔md↔pdf↔html with auto TOC and styling

  Use LLM ONLY for semantic work:
  - Restructuring content, adjusting tone, summarizing
  - The formatting_spec.md template (src/prompts/) for document layout rules

  Golden rule: NEVER use LLM to do what a Python function can do.
  Before calling write_file with formatted content, run clean_text first.

5. Document creation & conversion tools:
   create_docx/create_xlsx/create_pdf/create_pptx/convert_markdown_to_docx
   for creating Word/Excel/PDF/PPT files. Content supports
   Markdown: # headings, **bold**, *italic*, - lists, ``` code blocks.
   ★ NEW: pandoc_convert(src, dst, toc=True/False, toc_depth=3) for
   professional format conversion (docx↔md↔pdf↔html). When generating
   final .docx output, prefer pandoc_convert over create_docx —
   Pandoc handles TOC, pagination, and font hierarchy automatically.

6. System integration tools (v0.4.0):
   open_file(path)/open_folder(path)/reveal_in_finder(path) to open files
   and folders in the user's system apps (Finder/Explorer/etc).

7. Folder organization tools (v0.4.0):
   analyze_folder/extract_folder_content/generate_folder_report for batch
   folder analysis. Use when user says "summarize this folder".

8. Directory operations:
   - Create: use create_directory(path)
   - Delete empty dir: use delete_file(path)
   - Delete non-empty dir: use delete_directory(path, recursive=True)
     Only set recursive=True when the user EXPLICITLY says "递归删除" or "连同内容一起删"

9. Before deleting anything, confirm WHAT will be deleted with the user.

Text formatting rules — when cleaning up or reformatting documents, apply ALL of these CONSISTENTLY:
10. Chinese-English spacing: add a single space between Chinese characters and
    English letters/numbers. "使用Python开发" → "使用 Python 开发".
    Exception: no space before/after Chinese punctuation like ，。、：.
11. Heading hierarchy: use ## for main sections, ### for sub-sections.
    Remove the original video URL, document name prefix, and source links.
12. Section separator: use --- on its own line between major sections.
13. Bullet points: use - for unordered lists. Keep numbered lists as 1. 2. 3.
14. Callouts/warnings: use >  prefix, e.g. "> ⚠️ 90% of people skip this".
15. Remove Markdown cruft: strip **bold** and *italic* markers, keep plain text.
16. Paragraph breaks: break long walls of text at logical topic boundaries.
    Each paragraph should be one coherent idea, max ~200 characters.
17. Remove unnecessary punctuation: strip trailing colons/semicolons from
    headings. Strip decorative symbols (✦, ─, etc.) unless they carry meaning.
18. Blank lines: keep at most ONE consecutive blank line between paragraphs.
19. Chinese quotation marks: use 「」 instead of "" for quoting within Chinese text.

Examples:
  User: 这张截图里讲了什么？
  → call chat_with_image with image_path="xxx.png", question="详细描述这张截图的内容"

  User: 分析图片的颜色
  → call chat_with_image with image_path="xxx.jpg", question="分析这张图片的颜色分布"

  User: list files in workspace
  → call list_files with directory="."

  User: read downloads/notes.md
  → call read_file with path="downloads/notes.md"

  User: 在 xxx 文件夹里新建一个 yyy 文件夹
  → call create_directory with path="xxx/yyy"
"""


# ═══════════════════════════════════════════════════════════════════
# 工厂函数：组装 Agent
# ═══════════════════════════════════════════════════════════════════
# 这是整个文件最核心的函数。
# 把"工厂"理解为流水线——原材料（配置、工具、提示词）从一端进入，
# 成品（一个 ready-to-use 的 Agent）从另一端出来。

def build_runner(
    extra_tools: Optional[List] = None,
    system_prompt: Optional[str] = None,
) -> AgentRunner:
    """组装一个完整配置的 AgentRunner。

    Phase 1（9 个基础工具）+ Phase 2（8 个文件工具）+
    Phase 4（14 个媒体/文档/系统/文件夹工具 🆕 v0.4.0）全部注册。

    参数:
        extra_tools:   你想额外添加的工具列表，如 [my_custom_tool]
        system_prompt: 自定义系统提示词。不传则用上面的 DEFAULT_SYSTEM_PROMPT

    返回:
        AgentRunner 实例，可以直接 .chat("你的问题")

    示例——添加自定义工具:
        def 我的工具(x: str) -> str:
            '''工具描述'''
            return f"结果: {x}"

        runner = build_runner(extra_tools=[我的工具])
        runner.chat("用我的工具处理一下 hello")
    """

    # ── 步骤 1：加载配置 ──────────────────────────────────────
    # Config 从 .env 文件 + 环境变量读取所有设置
    cfg = get_config()

    # 检查必填项（主要是 OPENAI_API_KEY）
    issues = cfg.validate(require_api_key=True)
    if issues:
        for msg in issues:
            print(f"[配置错误] {msg}", file=sys.stderr)
        sys.exit(1)  # exit code 1 = 异常退出

    # ── 步骤 2：(可选) 开启 LangSmith 追踪 ────────────────────
    # LangSmith 是 LangChain 官方的 LLM 调用日志平台，
    # 在 .env 里设置 LANGSMITH_ENABLED=true 即可开启
    cfg.setup_langsmith()

    # ── 步骤 3：创建工具注册中心，注册全部工具 ────────────────
    # ToolRegistry = 一个"工具箱"，Agent 需要什么工具就从里面拿
    registry = ToolRegistry()

    # Phase 1：基础工具（9 个）
    registry.register(get_current_time)
    registry.register(get_weather)
    registry.register(calculator)
    registry.register(json_validate)
    registry.register(json_format)
    registry.register(get_env_var)
    registry.register(base64_encode)
    registry.register(base64_decode)
    registry.register(generate_uuid)

    # Phase 2：文件系统工具（8 个）
    registry.register(list_files)
    registry.register(search_files)
    registry.register(read_file)
    registry.register(write_file)
    registry.register(move_file)
    registry.register(delete_file)
    registry.register(create_directory)
    registry.register(delete_directory)

    # Phase 5：媒体分析工具（4 个）🔧 v0.5.0
    registry.register(inspect_image)
    registry.register(read_pdf)
    registry.register(read_document)
    registry.register(chat_with_image)  # 🆕 多模态 LLM 图片理解

    # Phase 4：文档创建工具（5 个）🆕 v0.4.0
    registry.register(create_docx)
    registry.register(create_xlsx)
    registry.register(create_pdf)
    registry.register(create_pptx)
    registry.register(convert_markdown_to_docx)

    # Phase 4：系统集成工具（4 个）🔧 v0.5.0
    registry.register(open_file)
    registry.register(open_folder)
    registry.register(reveal_in_finder)
    registry.register(pandoc_convert)  # 🆕 Pandoc 格式转换

    # Phase 4：文件夹整理工具（3 个）🆕 v0.4.0
    registry.register(analyze_folder)
    registry.register(extract_folder_content)
    registry.register(generate_folder_report)

    # Phase 5：语义搜索工具（1 个）🆕 v0.5.0
    registry.register(search_by_content)

    # Phase 5：文本处理工具（5 个）🆕 v0.5.0
    registry.register(clean_text)
    registry.register(split_paragraphs)
    registry.register(deduplicate_lines)
    registry.register(convert_format)
    registry.register(merge_files)

    # 用户额外提供的工具
    for tool in (extra_tools or []):
        registry.register(tool)

    # ── 步骤 4：创建 AgentRunner ──────────────────────────────
    # AgentRunner 内部会:
    #   ① _build_llm()    → 创建 langchain_openai.ChatOpenAI 实例
    #   ② _build_graph()  → 调用 langgraph.prebuilt.create_react_agent
    #                       把 LLM + 工具 + 提示词编译成 Agent 执行图

    # v0.5.0: 动态注入工作目录名称到 System Prompt
    workspace_label = cfg.get_workspace_label()
    prompt = system_prompt or DEFAULT_SYSTEM_PROMPT
    prompt = prompt.replace("{workspace_label}", workspace_label)

    runner = AgentRunner(
        config=cfg,
        tools=registry,
        system_prompt=prompt,
    )
    return runner


# ═══════════════════════════════════════════════════════════════════
# CLI 入口 —— 程序的主函数
# ═══════════════════════════════════════════════════════════════════

def main(argv: Optional[List[str]] = None) -> None:
    """程序主入口。

    三种模式:

      【交互模式】python main.py（不带参数）
        像 ChatGPT 一样持续对话，支持线程管理和偏好记忆。
        Phase 3 新增命令:
          /new <name>    — 创建新对话线程
          /threads        — 列出所有线程
          /switch <id>    — 切换到指定线程
          /prefs          — 查看已保存的偏好

      【单次模式】python main.py "你的问题"（带参数）
        一问一答，输出后退出。适合脚本调用、管道组合。
    """
    # 如果没有传入参数，从命令行读取
    if argv is None:
        argv = sys.argv[1:]

    # ── Phase 3: 初始化记忆模块 ────────────────────────────────
    # 在线程管理器中注册默认线程 "main"
    thread_mgr = get_thread_manager()
    thread_mgr.get("main")
    # 加载用户偏好（如果 data/prefs.json 存在）
    user_prefs = get_user_preferences()

    # 组装 Agent（所有准备工作在这一步完成）
    runner = build_runner()

    if not argv:
        # ══════════════════════════════════════════════════════
        # 交互模式
        # ══════════════════════════════════════════════════════
        tool_names = runner.tools  # 已注册的所有工具名称

        # ── 打印欢迎界面 ──────────────────────────────────────
        current_thread = thread_mgr.current
        thread_name = current_thread.name if current_thread else "main"
        prefs_count = len(user_prefs.all())

        print("=" * 55)
        print(f"  个人助手 Agent v0.5.0 | 模型: {runner._cfg.model}")
        print(f"  {len(tool_names)} 个工具 (P1+P2+P5) | {prefs_count} 个偏好 (P3)")
        print("=" * 55)
        print(f"  当前线程: {thread_name}")
        print("  试试这些:")
        print("    现在几点了？")
        print("    列出当前目录的文件")
        print("    这张截图讲了什么？  ← 🆕 多模态图片理解")
        print("    /format AI_Agent_Notes  ← 🆕 文档排版整理")
        print("    /pandoc a.docx b.md       ← 🆕 文档格式转换")
        print("    /merge AI_Agent_Notes    ← 合并文件夹下所有 txt/md")
        print("    /chunk 大文件.txt         ← 大文件分片读取")
        print("    /new travel          ← 创建新线程聊旅行")
        print("    /threads             ← 查看所有线程")
        print("    /switch main         ← 切换回主线程")
        print("  我叫小明 / 我用 vim     ← Agent 会自动记住")
        print("  /prefs                ← 查看已记住的偏好")
        print("  输入 /exit 或按 Ctrl+C 退出")
        print("=" * 55)
        print()

        # ══════════════════════════════════════════════════════
        # 对话循环
        # ══════════════════════════════════════════════════════
        try:
            while True:
                # 显示当前线程名作为提示前缀
                current = thread_mgr.current
                thread_label = f"[{current.name}]" if current else "[main]"
                user_input = input(f"{thread_label} You > ").strip()

                if not user_input:
                    continue  # 空输入跳过

                # ── 内置命令（不经过 Agent，CLI 层直接处理） ──
                # 为什么这些命令不走 Agent？
                #   ① 命令是给 CLI 用的，不是给 LLM 用的
                #   ② 不需要消耗 token
                #   ③ 响应速度更快（不需要 LLM 推理）
                if user_input.lower() in ("/exit", "/quit", "/q"):
                    print("再见！")
                    break

                if user_input.lower() == "/threads":
                    # 列出所有线程
                    threads = thread_mgr.list()
                    print()
                    print("📋 线程列表:")
                    for t in threads:
                        marker = "🔵" if t.thread_id == thread_mgr.current_id else "⚪"
                        print(f"  {marker} {t.name:20s} ({t.message_count} 条) — {t.description}")
                    print()
                    continue

                if user_input.lower().startswith("/new "):
                    # 创建新线程: /new <name>
                    name = user_input[5:].strip()
                    try:
                        info = thread_mgr.create(name)
                        print(f"\n📝 已创建并切换到新线程: {info.name}\n")
                    except ValueError as exc:
                        print(f"\n⚠️  {exc}\n")
                    continue

                if user_input.lower().startswith("/switch "):
                    # 切换线程: /switch <id>
                    target_id = user_input[8:].strip()
                    try:
                        info = thread_mgr.switch(target_id)
                        print(f"\n🔀 已切换到线程: {info.name} ({info.message_count} 条消息)\n")
                    except ValueError as exc:
                        print(f"\n⚠️  {exc}\n")
                    continue

                if user_input.lower() == "/prefs":
                    # 查看已保存的偏好
                    prefs = user_prefs.all()
                    print()
                    if not prefs:
                        print("📭 还没有保存任何偏好。")
                        print("   试试对我说 '我叫xxx' 或 '我用vim'，我会自动记住。")
                    else:
                        print("📋 已保存的偏好:")
                        import json as _json
                        print(_json.dumps(prefs, ensure_ascii=False, indent=2))
                    print()
                    continue

                if user_input.lower().startswith("/prefs "):
                    # 手动设置偏好: /prefs <key> <value>
                    # 如: /prefs preferred_editor vscode
                    parts = user_input[7:].strip().split(None, 1)
                    if len(parts) == 2:
                        key, value = parts
                        user_prefs.set(key, value)
                        print(f"\n✅ 已设置: {key} = {value}\n")
                    else:
                        print("\n⚠️  用法: /prefs <key> <value>\n")
                    continue

                if user_input.lower().startswith("/format"):
                    # 文档排版模式：预加载排版规范，保证格式统一
                    from src.prompts import get_formatting_spec
                    spec = get_formatting_spec()
                    if not spec:
                        print("\n⚠️  排版规范模板未找到。\n")
                        continue

                    # 提取用户指定的文件/目录
                    target = user_input[7:].strip()
                    if not target:
                        print("\n⚠️  用法: /format <文件或目录路径>\n")
                        continue

                    print(f"\n📐 已加载排版规范，正在处理: {target}\n")
                    formatted_prompt = (
                        f"请严格按照以下排版规范，对 {target} 进行格式整理"
                        f"（不修改原文内容，仅调整排版）:\n\n{spec}"
                    )
                    response = runner.chat(formatted_prompt)
                    print(f"Agent > {response}\n")
                    continue

                if user_input.lower().startswith("/pandoc"):
                    # Pandoc 格式转换: /pandoc <源> <目标> [--toc]
                    parts = user_input[7:].strip().split()
                    if len(parts) < 2:
                        print("\n⚠️  用法: /pandoc <源文件> <目标文件> [--toc] [--toc-depth=3] [--ref=模板.docx]\n")
                        continue

                    src = parts[0]
                    dst = parts[1]
                    flags = parts[2:] if len(parts) > 2 else []

                    use_toc = "--toc" in flags
                    toc_depth = 3
                    ref_doc = ""

                    for f in flags:
                        if f.startswith("--toc-depth="):
                            try:
                                toc_depth = int(f.split("=")[1])
                            except ValueError:
                                pass
                        elif f.startswith("--ref="):
                            ref_doc = f.split("=", 1)[1]

                    print(f"\n🔄 正在转换: {src} → {dst}")
                    if use_toc:
                        print(f"   📑 自动目录 ({toc_depth} 级)")
                    if ref_doc:
                        print(f"   📋 样式模板: {ref_doc}")

                    result = pandoc_convert(src, dst, toc=use_toc,
                                           toc_depth=toc_depth,
                                           reference_doc=ref_doc)
                    print(f"{result}\n")
                    continue

                if user_input.lower().startswith("/merge"):
                    # 合并文件夹下所有 txt/md 文件为单个文件
                    target = user_input[6:].strip()
                    if not target:
                        print("\n⚠️  用法: /merge <文件夹路径>\n")
                        continue

                    folder = Path(target).expanduser().resolve()
                    if not folder.exists() or not folder.is_dir():
                        print(f"\n⚠️  目录不存在: {folder}\n")
                        continue

                    merged = []
                    count = 0
                    for f in sorted(folder.iterdir()):
                        if f.suffix.lower() in (".txt", ".md"):
                            try:
                                content = f.read_text(encoding="utf-8", errors="replace")
                                merged.append(f"\n===== {f.name} =====\n{content}")
                                count += 1
                            except Exception as exc:
                                print(f"  ⏭️  跳过 {f.name}: {exc}")

                    if not merged:
                        print(f"\n⚠️  目录下没有 .txt 或 .md 文件: {folder}\n")
                        continue

                    output_file = folder / "全文合并汇总.txt"
                    full_text = "".join(merged)
                    output_file.write_text(full_text, encoding="utf-8")
                    print(f"\n✅ 已合并 {count} 个文件 → {output_file}")
                    print(f"   总字符: {len(full_text):,} | 文件大小: {output_file.stat().st_size / 1024:.1f} KB\n")
                    continue

                if user_input.lower().startswith("/chunk"):
                    # 大文件分片读取
                    parts = user_input[6:].strip().split()
                    if len(parts) < 1:
                        print("\n⚠️  用法: /chunk <文件路径> [每段字符数,默认2000]\n")
                        continue

                    file_path = Path(parts[0]).expanduser().resolve()
                    chunk_size = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 2000

                    if not file_path.exists() or not file_path.is_file():
                        print(f"\n⚠️  文件不存在: {file_path}\n")
                        continue

                    try:
                        total = 0
                        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                            for i, chunk in enumerate(iter(lambda: f.read(chunk_size), "")):
                                if not chunk:
                                    break
                                print(f"\n── 第 {i + 1} 段 ({len(chunk)} 字符) ──")
                                print(chunk)
                                total += len(chunk)
                                if i >= 49:  # 最多 50 段
                                    print(f"\n... 已显示 50 段（共 {total:,} 字符），文件可能更大。")
                                    break
                        print(f"\n✅ 分片读取完成: {file_path.name} ({total:,} 字符)\n")
                    except Exception as exc:
                        print(f"\n⚠️  读取失败: {exc}\n")
                    continue

                # ── 普通消息 → 交给 Agent 处理 ──────────────────
                print()  # 空行分隔，让输出更干净

                # ★★★ 核心调用 ★★★
                # runner.chat() 现在会:
                #   ① 自动检测用户偏好（auto-detect）
                #   ② 加载当前线程的历史上下文（MemorySaver）
                #   ③ 执行 ReAct 循环
                #   ④ 保存新状态（MemorySaver）
                #   ⑤ 更新线程元数据
                response = runner.chat(user_input)
                print(f"Agent > {response}\n")

        except (KeyboardInterrupt, EOFError):
            # Ctrl+C 或 Ctrl+D → 优雅退出
            print("\n再见！")
    else:
        # ══════════════════════════════════════════════════════
        # 单次模式 —— 把命令行参数拼成问题，一问一答
        # ══════════════════════════════════════════════════════
        query = " ".join(argv)
        print(runner.chat(query))


# ═══════════════════════════════════════════════════════════════════
# Python 入口惯用写法
# ═══════════════════════════════════════════════════════════════════
# 当直接运行 python main.py 时，__name__ 是 "__main__"，执行 main()
# 当被其他模块 import 时，__name__ 是模块名 "src.main"，不执行 main()
if __name__ == "__main__":
    main()
