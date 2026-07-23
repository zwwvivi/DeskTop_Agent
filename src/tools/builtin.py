"""Phase 1 内置工具 —— 个人助手的基础工具箱。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读
══════════════════════════════════════════════════════════════════════

这个文件里每一个函数都是一个"工具"——Agent 可以根据用户的需求，
自动选择并调用这些函数来完成任务。

工具 = 普通 Python 函数 + 文档字符串

  - 函数名（如 get_current_time）→ Agent 用它来决定"我该调哪个工具"
  - 文档字符串（函数下面那三引号里的文字）→ Agent 读它来理解"这个工具能干什么"
  - 参数类型注解（如 city: str）→ Agent 知道这个工具需要什么输入
  - 返回值 → 必须是字符串！因为 LLM 只能理解文本

══════════════════════════════════════════════════════════════════════
Phase 1 工具清单（8 个）
══════════════════════════════════════════════════════════════════════

  ★ 工具                    用途               优先级
  ─────────────────────────────────────────────────────
  get_current_time          获取当前时间        P0 ✅
  get_weather               查询城市天气        P0 ✅
  calculator                安全计算数学表达式   P0 ✅
  json_validate             验证 JSON 格式      P1 ✅
  json_format               格式化 JSON 字符串   P1 ✅
  get_env_var               读取环境变量        P1 ✅
  base64_encode             Base64 编码         P1 ✅
  base64_decode             Base64 解码         P1 ✅
  generate_uuid             生成 UUID           P2 ✅
"""

from __future__ import annotations

# ── 标准库导入 ──────────────────────────────────────────────────
# 这些是 Python 自带的模块，不需要 pip install
import base64
import datetime
import json
import os
import re           # 正则表达式，用来检查计算器输入是否安全
import uuid         # 生成 UUID（全局唯一标识符）
from typing import Any


# ═══════════════════════════════════════════════════════════════════
# 工具 1：获取当前时间
# ═══════════════════════════════════════════════════════════════════

def get_current_time() -> str:
    """获取当前日期和时间，返回 ISO 8601 格式的时间字符串。

    触发场景（用户说这些话时 Agent 会调用此工具）：
      - "现在几点了？"
      - "今天是几号？"
      - "当前时间"

    不需要参数，直接返回时间字符串。

    返回示例: "2026-07-20T14:30:00"
    """
    # datetime.datetime.now() → 获取系统本地时间
    # .isoformat(timespec="seconds") → 转成 ISO 8601 格式，精确到秒
    return datetime.datetime.now().isoformat(timespec="seconds")


# ═══════════════════════════════════════════════════════════════════
# 工具 2：查询天气（模拟数据）
# ═══════════════════════════════════════════════════════════════════
# 当前版本使用预设的模拟数据。
# Phase 1 之后可以接入真实天气 API（如和风天气、OpenWeatherMap）。

# 模拟天气数据库 —— 一个字典，key 是城市名，value 是天气描述
_WEATHER_DB: dict[str, str] = {
    "北京":   "晴，22°C ~ 33°C，东南风 2 级，空气质量良",
    "上海":   "多云转阴，25°C ~ 31°C，东北风 3 级，空气质量优",
    "广州":   "雷阵雨，26°C ~ 34°C，南风 2 级，空气质量良",
    "深圳":   "阵雨转多云，27°C ~ 33°C，西南风 2 级，空气质量优",
    "杭州":   "阴，23°C ~ 30°C，北风 1 级，空气质量良",
    "成都":   "小雨，20°C ~ 26°C，无持续风向，空气质量优",
    "武汉":   "晴转多云，24°C ~ 35°C，南风 2 级，空气质量轻度污染",
    "西安":   "晴，22°C ~ 36°C，东风 1 级，空气质量良",
    "南京":   "多云，23°C ~ 32°C，东北风 2 级，空气质量良",
    "重庆":   "阴转小雨，24°C ~ 30°C，无持续风向，空气质量良",
}


def get_weather(city: str) -> str:
    """查询指定城市的天气信息（当前为模拟数据）。

    触发场景：
      - "今天北京天气怎么样？"
      - "深圳热不热？"
      - "查一下杭州的天气"
      - "广州会下雨吗？"

    参数:
        city: 城市名称（中文），如 "北京"、"上海"。不需要带"市"字。

    返回:
        该城市的天气描述字符串。
        如果城市不在数据库中，会列出当前支持的城市。

    注意: 当前为模拟数据，Phase 1+ 将接入真实天气 API。
    """
    # 先尝试精确匹配
    if city in _WEATHER_DB:
        return f"{city}: {_WEATHER_DB[city]}"

    # 如果用户输入了 "xx市"，去掉 "市" 再试一次
    city_clean = city.rstrip("市")
    if city_clean in _WEATHER_DB:
        return f"{city_clean}: {_WEATHER_DB[city_clean]}"

    # 都没匹配到 → 返回提示，列出支持的城市
    supported = "、".join(sorted(_WEATHER_DB.keys()))
    return (
        f"⚠️  暂无 {city} 的天气数据。\n"
        f"当前支持的城市: {supported}\n"
        f"（如需更多城市，可在 src/tools/builtin.py 的 _WEATHER_DB 中添加）"
    )


# ═══════════════════════════════════════════════════════════════════
# 工具 3：安全计算器
# ═══════════════════════════════════════════════════════════════════
# 关键安全措施：只允许数字和数学运算符，拒绝任何代码注入
#
# ❌ 危险做法：eval("__import__('os').system('rm -rf /')")
# ✅ 安全做法：先检查表达式只能包含数学字符，然后用受限 eval

def calculator(expression: str) -> str:
    """安全地计算数学表达式。支持加减乘除、幂运算、括号、取余等。

    触发场景：
      - "帮我算一下 128 + 256"
      - "(100 - 30) * 1.5 等于多少？"
      - "2 的 10 次方是多少？"

    支持的运算符:
      + (加)  - (减)  * (乘)  / (除)
      ** (幂)  % (取余)  // (整除)
      () 括号改变优先级

    参数:
        expression: 数学表达式字符串，如 "(128 + 256) * 3 / 2"

    返回:
        计算结果字符串。

    安全说明:
        只允许数字、运算符、括号和小数点。任何包含字母、
        下划线等字符的输入都会被拒绝，防止代码注入攻击。
    """
    # ── 第 1 步：清理输入 ──
    # 去掉所有空格，统一处理
    expr = expression.replace(" ", "")

    if not expr:
        return "⚠️  请输入数学表达式，例如: 2 + 3 * 4"

    # ── 第 2 步：安全检查 ──
    # 只允许以下字符：数字 0-9、运算符 +-*/%.()、幂运算的 *
    # 如果表达式里有字母、下划线等 → 拒绝，可能是恶意输入
    #
    # 正则表达式 [^0-9+\-*/%.()] 的含义：
    #   [^...] → 匹配不在括号内的任意字符
    #   0-9    → 数字
    #   +\-*/%.() → 数学运算符（- 前面加 \ 是因为在 [] 里它有特殊含义）
    # 允许的字符: 数字 + 运算符 + 小数点 + 括号 + ^ (兼容 2^10 写法)
    illegal = re.findall(r"[^0-9+\-*/%.()^]", expr)
    if illegal:
        return (
            f"⚠️  表达式包含不允许的字符: {', '.join(set(illegal))}\n"
            f"只支持: 数字、运算符 (+, -, *, /, **, %, //) 和括号。"
        )

    # ── 第 3 步：替换幂运算符 ──
    # 用户可能输入 2**10（Python 语法），也可能输入 2^10（常见数学写法）
    # 但 ^ 在 Python 里是位异或，不是幂。这里做友好转换。
    # 注意：放在安全检查之后，因为 ^ 不在允许字符列表中
    expr = expr.replace("^", "**")

    # ── 第 4 步：计算 ──
    # eval() 可能很危险，但我们已经在第 2 步过滤了所有非法字符，
    # 并通过 __builtins__={} 禁止了所有 Python 内置函数。
    # 现在 expr 只能是 "123+456" 这样的纯数学表达式。
    try:
        # {"__builtins__": {}} → 禁止所有内置函数（如 __import__、open 等）
        result = eval(expr, {"__builtins__": {}})
    except ZeroDivisionError:
        return "⚠️  数学错误: 0 不能做除数"
    except SyntaxError:
        return f"⚠️  表达式语法错误: {expression}\n请检查括号是否匹配、运算符是否正确。"
    except Exception as exc:
        return f"⚠️  计算出错: {exc}"

    # ── 第 5 步：格式化返回 ──
    # 整数不显示小数部分（如 576），浮点数保留合理精度
    if isinstance(result, float):
        # 如果是整数值（如 4.0），显示成 4
        if result == int(result):
            result = int(result)
        else:
            # 保留最多 10 位有效数字，避免 1.999999999999 这种
            result = round(result, 10)

    return f"{expression.strip()} = {result}"


# ═══════════════════════════════════════════════════════════════════
# 工具 4：JSON 格式校验
# ═══════════════════════════════════════════════════════════════════

def json_validate(json_string: str) -> str:
    """验证字符串是否为合法 JSON，并显示其结构摘要。

    触发场景：
      - "帮我检查这段 JSON 是否正确"
      - "这个 JSON 格式对吗？"
      - "验证这个配置文件"

    参数:
        json_string: 待验证的 JSON 字符串

    返回:
        - 合法时: 显示类型 + 结构摘要（对象的键名或数组长度）
        - 不合法时: 显示具体错误位置和原因

    返回示例:
        ✅ "合法的 JSON 对象，键: ['name', 'age', 'email']"
        ❌ "无效 JSON: Expecting ',' delimiter: line 3 column 5"
    """
    try:
        data = json.loads(json_string)
    except json.JSONDecodeError as exc:
        return f"❌ 无效 JSON: {exc}"

    if isinstance(data, dict):
        return f"✅ 合法的 JSON 对象，键: {list(data.keys())[:20]}"
    if isinstance(data, list):
        return f"✅ 合法的 JSON 数组，共 {len(data)} 个元素"
    return f"✅ 合法的 JSON 值，类型: {type(data).__name__}"


# ═══════════════════════════════════════════════════════════════════
# 工具 5：JSON 格式化
# ═══════════════════════════════════════════════════════════════════

def json_format(json_string: str) -> str:
    """将 JSON 字符串格式化（美化），使其更易读。

    触发场景：
      - "帮我把这段 JSON 格式化一下"
      - "这个 JSON 太乱了，帮我整理"
      - "美化这个 JSON"

    参数:
        json_string: 待格式化的 JSON 字符串（可能压缩在一行里）

    返回:
        格式化后的 JSON（带缩进，每层 2 个空格）。
        如果输入不是合法 JSON，返回错误信息。

    返回示例:
        {
          "name": "张三",
          "age": 25
        }
    """
    try:
        data = json.loads(json_string)
        # indent=2        → 每层缩进 2 个空格
        # ensure_ascii=False → 中文不转义（显示"张三"而不是"张三"）
        formatted = json.dumps(data, indent=2, ensure_ascii=False)
        return f"✅ 格式化成功:\n{formatted}"
    except json.JSONDecodeError as exc:
        return f"❌ 不是合法 JSON，无法格式化: {exc}"


# ═══════════════════════════════════════════════════════════════════
# 工具 6：环境变量读取（安全子集）
# ═══════════════════════════════════════════════════════════════════

def get_env_var(name: str) -> str:
    """读取系统环境变量的值。出于安全原因，仅允许读取非敏感变量。

    安全规则：
      ✅ 可读: PATH, HOME, USER, SHELL, LANG, TERM, PYTHON* 等系统变量
      ❌ 拒绝: 包含 KEY, SECRET, TOKEN, PASSWORD 的变量名

    触发场景：
      - "我的 HOME 目录在哪？"
      - "系统用的什么 SHELL？"

    参数:
        name: 环境变量名称（不区分大小写）

    返回:
        变量值，或"变量不存在"/"不允许读取"的提示
    """
    upper = name.upper()

    # 安全检查：变量名不能包含敏感关键词
    safe_prefixes = ("PATH", "HOME", "USER", "SHELL", "LANG", "TERM", "PYTHON")
    is_safe_prefix = upper.startswith(safe_prefixes)
    has_sensitive = any(
        keyword in upper
        for keyword in ("KEY", "SECRET", "TOKEN", "PASSWORD")
    )

    if not (is_safe_prefix and not has_sensitive):
        return f"⚠️  出于安全考虑，不允许读取 '{name}'"

    value = os.getenv(name)
    if value is None:
        return f"环境变量 '{name}' 未设置"

    return value


# ═══════════════════════════════════════════════════════════════════
# 工具 7：Base64 编码
# ═══════════════════════════════════════════════════════════════════
# Base64 是一种将二进制数据（或任意文本）转成纯 ASCII 字符的编码方式。
# 常见用途：在 JSON/URL 中传输二进制数据、隐藏 Email 地址防爬虫等。

def base64_encode(text: str) -> str:
    """将文本进行 Base64 编码。

    触发场景：
      - "把这串文字转成 Base64"
      - "帮我编码一下这个字符串"

    参数:
        text: 要编码的原始文本（支持中文）

    返回:
        Base64 编码后的字符串

    返回示例:
        "你好" → "5L2g5aW9"
    """
    # 步骤：
    #   1. text.encode("utf-8") → 把字符串转成字节（Base64 操作的是字节，不是字符）
    #   2. base64.b64encode(...) → 编码
    #   3. .decode("utf-8") → 转回字符串格式，因为 LLM 只处理文本
    encoded_bytes = base64.b64encode(text.encode("utf-8"))
    encoded_str = encoded_bytes.decode("utf-8")
    return f'"{text}" 的 Base64 编码: {encoded_str}'


# ═══════════════════════════════════════════════════════════════════
# 工具 8：Base64 解码
# ═══════════════════════════════════════════════════════════════════

def base64_decode(encoded_text: str) -> str:
    """将 Base64 编码的字符串解码为原始文本。

    触发场景：
      - "把这串 Base64 解码"
      - "帮我看看这个编码的内容是什么"

    参数:
        encoded_text: Base64 编码的字符串

    返回:
        解码后的原始文本。
        如果输入不是合法 Base64，返回错误提示。

    返回示例:
        "5L2g5aW9" → "你好"
    """
    try:
        # 步骤：
        #   1. encoded_text.encode("utf-8") → 转字节
        #   2. base64.b64decode(...) → 解码
        #   3. .decode("utf-8") → 转回字符串
        decoded_bytes = base64.b64decode(encoded_text.encode("utf-8"))
        decoded_str = decoded_bytes.decode("utf-8")
        return f'"{encoded_text}" 解码结果: {decoded_str}'
    except Exception as exc:
        # base64.b64decode 在遇到非法字符时会抛 binascii.Error
        return f"⚠️  解码失败: 输入不是合法的 Base64 字符串 ({exc})"


# ═══════════════════════════════════════════════════════════════════
# 工具 9：生成 UUID
# ═══════════════════════════════════════════════════════════════════
# UUID = Universally Unique Identifier（全局唯一标识符）
# 长度固定 36 个字符（如 550e8400-e29b-41d4-a716-446655440000）
# 常见用途：数据库主键、文件名去重、分布式系统中的 ID

def generate_uuid() -> str:
    """生成一个随机的 UUID v4（全局唯一标识符）。

    触发场景：
      - "帮我生成一个 UUID"
      - "来个随机 ID"
      - "给我一个唯一标识符"

    不需要参数。

    返回:
        格式为 xxxxxxxx-xxxx-4xxx-xxxx-xxxxxxxxxxxx 的 UUID 字符串。
        每次调用都会生成不同的值。
    """
    # uuid.uuid4() 生成随机 UUID（基于随机数，不是时间戳）
    # str() 转成字符串格式
    return str(uuid.uuid4())
