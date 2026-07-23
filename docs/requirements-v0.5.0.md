# AGENT v0.5.0 — 多模态大模型重构

> 版本: v0.5.0-draft
> 日期: 2026-07-20
> 状态: 待评审
> 前置: v0.4.0（智能文件识别与协作助手）

---

## 一、重构动机：当前实现 vs 新架构

### 1.1 核心问题

当前 v0.4.0 的实现思路是"**用 Python 库做文件内容理解**"：

```
当前架构（v0.4.0）：
  用户: "这张截图里讲了什么？"
    → read_file (M-04 路由)
      → inspect_image (Pillow 做颜色量化、色系统计)
      → 返回: "粉色系 62%，蓝色系 15%..." 
      → ❌ 用户问的是图片内容，得到的却是颜色分布
```

问题根因：**`inspect_image` 用 Pillow 做颜色分析，它根本不知道图片里"讲了什么"**。SRS v0.4.0 的 M-01 定义的就是"图片色彩分析"，但从一开始就设错了方向——用户真正需要的是"看懂图片内容"，不是"统计颜色占比"。

同理：
- `read_pdf` 用 pdfplumber 提取文字 → 只能做机械的文本搬运，不会理解、总结、回答
- `read_document` 用 python-docx/openpyxl 提取文字 → 同上

整个 v0.4.0 的媒体分析层做的是**数据搬运**，理解能力为零。

### 1.2 新架构

```
新架构（v0.5.0）：
  用户: "这张截图里讲了什么？"
    → read_file 读取图片二进制
    → 直接把图片 bytes 发给 Qwen3.6-Plus（多模态）
    → LLM: "这张截图显示了一个电商后台的订单列表，共 23 笔订单，
            总金额 ¥12,850，其中 3 笔待发货..."
    → ✅ 真正"看懂"了图片内容
```

**核心变化**：底层 Python 工具只负责文件 I/O 和格式解析（把 bytes 读出来），内容理解、总结、回答全部交给多模态大模型。

### 1.3 分工原则

```
┌─────────────────────────────────────────────────────────────┐
│                    新架构分工                                │
│                                                             │
│  确定性任务（Python 工具）         智能任务（多模态大模型）     │
│  ┌─────────────────────────┐    ┌─────────────────────────┐ │
│  │ • 文件遍历与元数据读取    │    │ • 图片内容理解            │ │
│  │ • 目录扫描、模糊匹配      │    │ • 文档语义理解与问答      │ │
│  │ • 文件移动/删除/重命名    │    │ • 自然语言指令拆解        │ │
│  │ • PDF/Word/Excel 文本提取 │    │ • 表格/Word 结构化生成    │ │
│  │ • 图片 Base64 编码        │    │ • 多步骤任务规划          │ │
│  │ • 沙箱路径校验            │    │ • 对话记忆                │ │
│  │ • Shell 命令执行          │    │ • 文件内容摘要与分类      │ │
│  └─────────────────────────┘    └─────────────────────────┘ │
│                                                             │
│  数据流:                                                    │
│  文件 → Python工具提取原始内容 → 发给多模态LLM → LLM理解/生成│
└─────────────────────────────────────────────────────────────┘
```

---

## 二、模型选型与路由

### 2.1 模型矩阵

| 角色 | 模型 ID | 能力 | 适用场景 | 预估占比 |
|------|---------|------|----------|----------|
| **主力** | `qwen3.6-plus` | 多模态理解 + Function Calling + 长文本 | 图片解读、文档问答、任务规划、内容生成 | ~90% |
| **轻量** | `qwen3.6-flash` | 文本理解 + 基础 Function Calling | 简单对话、文件列表、状态查询、"现在几点了" | ~10% |
| **OCR 兜底** | `qwen3.5-ocr` | 专项文档/表格/手写体 OCR | 模糊扫描件、手写笔记、表格密集的图片 | 按需调用 |

### 2.2 路由策略

```
用户消息 → Router 判断复杂度
  ├── 简单指令（无文件、无图片、单步操作）
  │     → qwen3.6-flash
  │     例: "列出下载目录的文件"、"现在几点了"、"创建一个文件夹"
  │
  ├── 中等指令（含文件读取、文本处理、多步操作）
  │     → qwen3.6-plus
  │     例: "帮我看看 notes.md 写了什么"、"把日志里的错误汇总一下"
  │
  ├── 多模态指令（含图片/PDF/Office 文件）
  │     → qwen3.6-plus（多模态模式）
  │     例: "这张截图讲了什么"、"分析合同.pdf 的条款"
  │
  └── OCR 专项（用户明确需要文字提取）
        → qwen3.5-ocr
        例: "把这张扫描件里的文字全部提取出来"
```

### 2.3 路由判断逻辑

```python
def route_model(user_input: str, context: dict) -> str:
    """根据用户输入和上下文选择合适的模型。"""
    
    # 1. 包含图片/PDF/Office 文件 → 多模态 Plus
    if context.get("has_media"):
        return "qwen3.6-plus"
    
    # 2. 用户明确要求 OCR → OCR 专项
    if any(kw in user_input for kw in ["提取文字", "OCR", "识别文字", "扫描件"]):
        return "qwen3.5-ocr"
    
    # 3. 简单单步操作 → Flash
    simple_patterns = [
        "几点了", "今天几号", "列表", "列出", "创建文件夹",
        "删除", "移动", "重命名", "打开", "天气",
    ]
    if any(p in user_input for p in simple_patterns) and not context.get("has_file"):
        return "qwen3.6-flash"
    
    # 4. 默认 → Plus
    return "qwen3.6-plus"
```

---

## 三、工具层重构

### 3.1 保留的工具（无需改动）

Phase 1 基础工具（9 个）：
- `get_current_time`、`get_weather`、`calculator`、`json_validate`、`json_format`、`get_env_var`、`base64_encode`、`base64_decode`、`generate_uuid`

Phase 2 文件系统工具（8 个）：
- `list_files`、`search_files`、`read_file`、`write_file`、`move_file`、`delete_file`、`create_directory`、`delete_directory`

Phase 4 系统集成工具（3 个）：
- `open_file`、`open_folder`、`reveal_in_finder`

### 3.2 需要重构的工具

#### A. `inspect_image` → 重构为 `read_image_for_llm`

**当前**：用 Pillow 做颜色分析，返回色系统计报告。**LLM 从未见过图片本身**。

**改为**：读取图片文件 → Base64 编码 → 返回给 LLM 附带元信息：

```python
def read_image_for_llm(path: str) -> str:
    """读取图片并编码为 Base64，供多模态 LLM 直接理解。
    
    返回格式（JSON 字符串，方便 LLM 解析）:
    {
      "type": "image",
      "mime_type": "image/png",
      "base64": "iVBORw0KGgo...",
      "width": 1920,
      "height": 1080,
      "file_size": "2.3 MB",
      "file_name": "screenshot.png"
    }
    
    注: 颜色分析逻辑完全删除。LLM 看图片比 Pillow 统计颜色准得多。
    """
```

**删除的逻辑**：
- `_dominant_colors()` — 颜色量化
- `_brightness_info()` — 亮度分析
- `_COLOR_DB` — 140 色映射表
- `_rgb_to_hsv()`、`_color_dist()`、`_nearest_name()`、`_classify_color()`

#### B. `read_pdf` → 重构为 `read_pdf_for_llm`

**当前**：用 pdfplumber 提取文本，截断后返回。文本是"死"的——LLM 看到的是被截断的文本片段。

**改为**：提取 PDF 文本后，不做截断式的"返回文本"，而是**将文本结构化地传递给 LLM**：

```python
def read_pdf_for_llm(path: str, pages: str = "all") -> str:
    """提取 PDF 文本内容，结构化输出给 LLM。
    
    关键改动:
    1. 移除 3000 字符截断 → 改为按页分块返回
    2. 每页标注页码 + 总页数
    3. 表格数据保持 Markdown 表格格式
    4. 不再做 "⚠️ PDF 较大" 这类面向人类的警告 →
       改为机器可解析的 {"warning": "...", "truncated": true} 结构
    """
```

#### C. `read_document` → 重构为 `read_document_for_llm`

**当前**：提取 Word/Excel/PPT 文本后截断返回。

**改为**：结构化提取，给 LLM 最完整的信息：

```python
def read_document_for_llm(path: str) -> str:
    """读取 Office 文档并结构化输出。
    
    改动:
    1. Word: 保留标题层级（用 Markdown #/##/### 标注）
    2. Excel: 前 100 行转为 Markdown 表格（原 50 行太少）
    3. PPT:  保留幻灯片序号 + 标题 + 正文
    4. 移除所有截断式的 "已截断 (共 XX 段)" 警告 →
       改为结构化 truncation 标记
    """
```

### 3.3 需要新增的工具

#### D. `chat_with_image`（新增）

```python
def chat_with_image(image_path: str, question: str) -> str:
    """将图片发送给多模态 LLM 进行理解/问答。
    
    这是 v0.5.0 最核心的新工具。它直接调用 Qwen3.6-Plus 的多模态 API，
    把图片 Base64 + 用户问题一起发给模型。
    
    触发场景:
      - "这张截图里讲了什么？"
      - "分析这张报表的趋势"
      - "图片里有粉色裙子吗？"
      - "提取这张表格里的数据"
    
    参数:
        image_path: 图片路径
        question:   关于图片的问题
    
    返回:
        LLM 对图片的理解回复
    """
```

#### E. `summarize_file`（新增）

```python
def summarize_file(path: str) -> str:
    """读取任意文件并让 LLM 生成摘要。
    
    内部调用链: read_file → 提取原始内容 → 发给 LLM → 返回摘要
    
    触发场景:
      - "总结一下这个 PDF"
      - "这份合同讲了什么？"
      - "帮我概括这篇文章"
    """
```

#### F. `search_by_content`（新增）

```python
def search_by_content(directory: str, description: str) -> str:
    """按语义描述搜索文件内容（非关键词匹配）。
    
    当前 search_files 只能按文件名或关键词匹配。
    这个工具将每个文件摘要发给 LLM，让 LLM 判断哪些文件匹配语义描述。
    
    触发场景:
      - "找出所有讲运营报表的文件"
      - "哪些合同涉及违约金条款？"
      - "找出包含价格信息的 Excel"
    
    实现: 
      ① 遍历目录 → 提取每个文件摘要
      ② 将 [文件列表 + 摘要 + 用户描述] 发给 Flash（轻量）
      ③ LLM 返回匹配的文件路径列表
    """
```

### 3.4 需要删除的工具

| 工具 | 原因 |
|------|------|
| `inspect_image` | 颜色分析无意义，被 `chat_with_image` 替代 |
| 相关的颜色分析辅助函数 | `_dominant_colors`, `_brightness_info`, `_COLOR_DB` 等 |

### 3.5 `read_file` M-04 智能路由的调整

当前 M-04 路由：
```
图片 → inspect_image (颜色分析)  ← 删除
PDF  → read_pdf (文本提取)      ← 保留但重构
文档 → read_document (文本提取)  ← 保留但重构
```

新 M-04 路由：
```
图片 → read_image_for_llm (Base64 编码) → LLM 理解
PDF  → read_pdf_for_llm (结构化提取)    → LLM 理解
文档 → read_document_for_llm (结构化提取) → LLM 理解
```

---

## 四、多模态 LLM 客户端层（新增）

### 4.1 问题

当前 `AgentRunner._build_llm()` 只创建了一个 `ChatOpenAI` 实例（[base.py:461-487](src/agent/base.py#L461)），所有工具调用、所有消息都走同一个模型。没有多模态能力，也没有模型路由。

### 4.2 新增 `LLMClient` 层

```python
# src/llm/ 目录（新增）
src/llm/
├── __init__.py
├── client.py       # LLMClient — 统一的 LLM 调用接口
├── router.py       # ModelRouter — 模型路由逻辑
└── multimodal.py   # 多模态消息构建（图片 Base64 → API 消息格式）
```

#### `LLMClient`

```python
class LLMClient:
    """统一的 LLM 调用客户端。
    
    封装了 Qwen3.6-Plus / Flash / OCR 三个模型的调用细节。
    支持:
      - 纯文本对话
      - 多模态对话（文本 + 图片）
      - 模型路由（自动选择 Plus/Flash/OCR）
    """
    
    def chat(self, messages: list, model: str = "auto") -> str: ...
    def chat_with_image(self, image_base64: str, prompt: str) -> str: ...
    def route(self, user_input: str, context: dict) -> str: ...
```

#### `ModelRouter`（模型路由）

```python
class ModelRouter:
    """根据用户输入和上下文选择合适的模型。
    
    规则见第二章 2.3 节。
    路由结果会被 LLMClient 用于选择具体的 API endpoint。
    """
    
    PLUS = "qwen3.6-plus"
    FLASH = "qwen3.6-flash"  
    OCR = "qwen3.5-ocr"
    
    def route(self, user_input: str, ctx: dict) -> str: ...
```

### 4.3 与 LangGraph 的关系

当前 Agent 使用 `langgraph.prebuilt.create_react_agent` 创建 ReAct 循环。这个循环里的 "LLM 节点" 是 `ChatOpenAI` 实例。

v0.5.0 不改变这个架构，但需要让 `ChatOpenAI` 指向 Qwen3.6-Plus 的 API。阿里云百炼 DashScope 提供 OpenAI 兼容接口，`ChatOpenAI(base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")` 可以直接对接。

对于多模态图片消息，需要在消息构建时把图片 Base64 嵌入到 `content` 中（OpenAI Vision API 格式）。

---

## 五、RAG 文件摘要检索（新增 Phase）

### 5.1 动机

当前 `search_files` 只能按文件名或关键词匹配。用户问"上个月的报表在哪"时，Agent 需要逐个读取文件才能找到。如果有 500 个文件，这完全不可行。

### 5.2 方案

```
文件变更 → 自动生成摘要 → 向量化 → 存入向量库
                                  ↓
用户模糊提问 → 向量检索 → 找到相关文件 → 交给 LLM 总结
```

### 5.3 实现计划

| 步骤 | 内容 |
|------|------|
| 1 | 对接阿里云百炼 `text-embedding-v4` 向量化模型 |
| 2 | 创建 `src/rag/` 模块：文件摘要生成、向量化、存储/检索 |
| 3 | 文件索引触发时机：①首次启动扫描全量 ②新增/修改文件时增量更新 |
| 4 | 新增 `search_semantic` 工具：语义搜索文件内容 |
| 5 | 向量存储：先用 JSON 文件（轻量），后续可迁移到 ChromaDB/FAISS |

### 5.4 数据流

```
① 文件索引（首次启动或文件变更时）:
   文件 → 提取文本/元信息 → text-embedding-v4 → 向量 → 存入索引

② 语义搜索（用户提问时）:
   用户: "上个月的销售报表在哪？"
     → text-embedding-v4(用户问题) → 向量
     → 与索引中的文件向量做相似度匹配
     → 返回 Top-K 相关文件
     → LLM 总结: "找到 3 个相关文件: sales_2026-06.xlsx, ..."
```

---

## 六、对话记忆持久化

### 6.1 问题

当前 MemorySaver 是进程内 dict，ThreadManager 也是纯内存。重启后全部丢失。

### 6.2 方案

| 组件 | 当前 | 改为 |
|------|------|------|
| 对话历史 | MemorySaver (内存 dict) | SqliteSaver (langgraph-checkpoint-sqlite) |
| 线程元数据 | ThreadManager (内存 dict) | `data/threads.json` 持久化 |
| 用户偏好 | `data/prefs.json` ✅ | 无需改动 |

---

## 七、功能对照表

| 用户场景 | v0.4.0 行为 | v0.5.0 行为 |
|----------|-------------|-------------|
| "这张截图讲了什么" | 返回颜色分布（🚫 答非所问） | 多模态 LLM 理解图片内容，描述截图信息 |
| "分析合同.pdf 的条款" | 机械提取文本，截断 3000 字符 | 提取全文 → 发给 LLM → LLM 分析条款 |
| "找出所有讲运营的报表" | search_files 按文件名搜 "运营" | 语义搜索 + LLM 理解每个文件内容 |
| "这个表格截图转成 Excel" | 无此能力 | 多模态 LLM 识别表格结构 → 代码生成 Excel |
| "有没有粉色裙子的图片" | inspect_image 返回颜色分布 | 多模态 LLM 看图片内容，回答有/没有 |
| "上个月的报表在哪" | 需要手动翻目录 | RAG 向量检索 → 直接定位 |
| 对话跨重启 | 重启后全部忘记 | SqliteSaver + threads.json 持久化 |

---

## 八、实施计划

### Phase 5a：多模态核心（优先）
- [ ] 新增 `src/llm/` 模块：`LLMClient` + `ModelRouter`
- [ ] 重构 `inspect_image` → `read_image_for_llm`（Base64 编码）
- [ ] 新增 `chat_with_image` 工具
- [ ] 重构 `read_pdf` / `read_document` → 结构化输出
- [ ] 更新 `read_file` M-04 路由
- [ ] 更新 System Prompt 适配多模态能力
- [ ] 删除颜色分析相关代码

### Phase 5b：智能搜索 + 记忆持久化
- [ ] 新增 `search_by_content` 工具（基于 LLM 的语义搜索）
- [ ] `SqliteSaver` 替换 `MemorySaver`
- [ ] `ThreadManager` 持久化到 `threads.json`
- [ ] 模型路由在实际对话中生效

### Phase 5c：RAG 文件摘要检索
- [ ] 新增 `src/rag/` 模块
- [ ] 对接 `text-embedding-v4`
- [ ] 文件摘要自动索引
- [ ] 新增 `search_semantic` 工具
- [ ] 增量索引更新

---

## 九、目录结构变更

```
AGENT/
├── src/
│   ├── llm/                    # 🆕 多模态 LLM 客户端
│   │   ├── __init__.py
│   │   ├── client.py           # LLMClient（统一调用接口）
│   │   ├── router.py           # ModelRouter（Plus/Flash/OCR 路由）
│   │   └── multimodal.py       # 多模态消息构建
│   │
│   ├── rag/                    # 🆕 RAG 文件摘要检索
│   │   ├── __init__.py
│   │   ├── indexer.py          # 文件摘要索引器
│   │   ├── embeddings.py       # text-embedding-v4 对接
│   │   └── store.py            # 向量存储（JSON / ChromaDB）
│   │
│   ├── tools/
│   │   ├── media.py            # 🔧 重构: read_image_for_llm, read_pdf_for_llm, read_document_for_llm
│   │   ├── documents.py        # 保持不变
│   │   ├── filesystem.py       # 🔧 M-04 路由更新
│   │   └── search.py           # 🆕 search_by_content, search_semantic
│   │
│   └── agent/
│       ├── base.py             # 🔧 AgentRunner 集成 LLMClient + 模型路由
│       └── memory.py           # 🔧 ThreadManager 持久化 + SqliteSaver
│
├── data/
│   ├── index/                  # 🆕 向量索引存储
│   └── threads.json            # 🆕 线程元数据持久化
```

---

## 十、验收标准

### Phase 5a
- [ ] 用户说"这张图片里有什么" → Agent 调用多模态 LLM → 返回图片内容描述（而非颜色统计）
- [ ] 用户说"这个 PDF 讲了什么" → Agent 提取文本 → LLM 理解 → 返回摘要
- [ ] 对话中涉及图片时，自动使用 `qwen3.6-plus`（多模态）
- [ ] 简单对话（问时间、列文件）走 `qwen3.6-flash`
- [ ] `inspect_image` 的颜色分析代码已删除

### Phase 5b
- [ ] 重启后对话历史保留（SqliteSaver）
- [ ] `/threads` 列表重启后保留
- [ ] "找出所有涉及价格的合同" → 语义搜索定位文件
- [ ] 模型路由在交互模式中自动生效

### Phase 5c
- [ ] 文件变更后自动更新摘要索引
- [ ] "上个月的报表在哪" → 向量检索 + LLM 总结 → 直接定位
- [ ] 索引文件大小可控（500 个文件 < 10MB）
