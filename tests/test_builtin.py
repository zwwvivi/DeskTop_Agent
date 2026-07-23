"""Phase 1 工具单元测试。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读 — 什么是单元测试？
══════════════════════════════════════════════════════════════════════

单元测试 = 给每个函数写一段"验证代码"，确保它行为正确。

为什么写测试？
  - 改了代码之后跑一遍测试，3 秒钟就能知道有没有改坏东西
  - 测试本身就是"文档"——看测试就知道这个函数应该怎么用
  - 帮你提前想到边界情况（输空字符串会怎样？输入非法数据呢？）

运行方式:
  cd AGENT/
  source venv/bin/activate
  python -m pytest tests/test_builtin.py -v

  -v 参数 = verbose，显示每个测试的名字和结果
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 把项目根目录加到 sys.path，确保能 import src
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.tools.builtin import (
    base64_decode,
    base64_encode,
    calculator,
    generate_uuid,
    get_current_time,
    get_env_var,
    get_weather,
    json_format,
    json_validate,
)
from src.agent.base import ToolRegistry


# ═══════════════════════════════════════════════════════════════════
# get_current_time 测试
# ═══════════════════════════════════════════════════════════════════

class TestGetCurrentTime:
    """测试：获取当前时间"""

    def test_returns_string(self):
        """返回的应该是字符串"""
        result = get_current_time()
        assert isinstance(result, str), f"期望 str，实际是 {type(result)}"

    def test_iso_format(self):
        """返回的时间字符串应该符合 ISO 8601 格式（包含 T 分隔符）"""
        result = get_current_time()
        # ISO 8601 格式示例: "2026-07-20T14:30:00"
        assert "T" in result, f"{result!r} 应该包含 'T'（ISO 8601 格式）"

    def test_not_empty(self):
        """返回的时间不应为空字符串"""
        result = get_current_time()
        assert len(result) > 0


# ═══════════════════════════════════════════════════════════════════
# get_weather 测试
# ═══════════════════════════════════════════════════════════════════

class TestGetWeather:
    """测试：天气查询"""

    def test_known_city(self):
        """已知城市应该返回天气信息"""
        result = get_weather("北京")
        assert "北京" in result
        assert "°C" in result  # 包含温度信息

    def test_city_with_shi_suffix(self):
        """输入 '北京市' 应该也能查到（自动去 '市' 字）"""
        result = get_weather("北京市")
        assert "北京" in result
        assert "°C" in result

    def test_unknown_city(self):
        """未知城市应该给出提示"""
        result = get_weather("火星")
        assert "暂无" in result or "⚠" in result

    def test_unknown_city_lists_supported(self):
        """未知城市时应该列出支持的城市"""
        result = get_weather("不存在的城市")
        assert "支持的城市" in result


# ═══════════════════════════════════════════════════════════════════
# calculator 测试
# ═══════════════════════════════════════════════════════════════════

class TestCalculator:
    """测试：安全计算器"""

    def test_basic_addition(self):
        """基本加法"""
        result = calculator("1 + 2")
        assert "3" in result

    def test_mixed_operations(self):
        """加减乘除混合运算 + 运算符优先级"""
        result = calculator("(128 + 256) * 3 / 2")
        # (128+256)=384, 384*3=1152, 1152/2=576
        assert "576" in result

    def test_power(self):
        """幂运算: 2**10 = 1024"""
        result = calculator("2 ** 10")
        assert "1024" in result

    def test_power_with_caret(self):
        """幂运算友好输入: 2^10 → 自动转换成 2**10"""
        result = calculator("2^10")
        assert "1024" in result

    def test_division_by_zero(self):
        """除以 0 应该返回友好的错误提示（不抛出异常）"""
        result = calculator("1 / 0")
        assert "0 不能做除数" in result

    def test_illegal_characters_rejected(self):
        """包含非法字符时应该拒绝（防止代码注入）"""
        result = calculator("__import__('os').system('ls')")
        assert "不允许" in result or "⚠" in result

    def test_letters_rejected(self):
        """包含字母时应该拒绝"""
        result = calculator("abc + 123")
        assert "不允许" in result or "⚠" in result

    def test_empty_input(self):
        """空输入应该给出提示"""
        result = calculator("")
        assert "请输入" in result

    def test_syntax_error(self):
        """语法错误给出友好提示（不崩溃）"""
        result = calculator("2 + ) 3")  # 括号不匹配
        assert "⚠" in result or "语法" in result or "出错" in result

    def test_float_result(self):
        """浮点数结果应该正确返回"""
        result = calculator("5 / 2")
        assert "2.5" in result


# ═══════════════════════════════════════════════════════════════════
# json_validate 测试
# ═══════════════════════════════════════════════════════════════════

class TestJsonValidate:
    """测试：JSON 校验"""

    def test_valid_object(self):
        """合法 JSON 对象"""
        result = json_validate('{"name": "test", "age": 25}')
        assert "✅" in result

    def test_valid_array(self):
        """合法 JSON 数组"""
        result = json_validate('[1, 2, 3]')
        assert "✅" in result
        assert "数组" in result
        assert "3" in result  # 3 个元素

    def test_invalid_json(self):
        """不合法 JSON"""
        result = json_validate('{"name": test}')  # 少引号
        assert "❌" in result


# ═══════════════════════════════════════════════════════════════════
# json_format 测试
# ═══════════════════════════════════════════════════════════════════

class TestJsonFormat:
    """测试：JSON 格式化"""

    def test_formats_compact_json(self):
        """压缩 JSON 应该被展开格式化"""
        result = json_format('{"name":"张三","age":25}')
        assert "✅" in result
        assert "\n" in result  # 有换行 = 已格式化
        assert "张三" in result  # 中文没有被转义

    def test_invalid_json_rejected(self):
        """不合法 JSON 不能格式化"""
        result = json_format("not json")
        assert "❌" in result


# ═══════════════════════════════════════════════════════════════════
# get_env_var 测试
# ═══════════════════════════════════════════════════════════════════

class TestGetEnvVar:
    """测试：环境变量读取"""

    def test_read_home(self):
        """读取 HOME 环境变量（在所有系统上都存在）"""
        result = get_env_var("HOME")
        # 在 macOS/Linux 上 HOME 一定存在
        assert "/" in result or "HOME" in result or "未设置" in result

    def test_secret_rejected(self):
        """不能读取包含 KEY 的环境变量"""
        result = get_env_var("OPENAI_API_KEY")
        assert "不允许" in result or "⚠" in result

    def test_nonexistent_var(self):
        """不存在的环境变量应有提示"""
        result = get_env_var("THIS_VAR_DOES_NOT_EXIST_XYZ")
        assert "未设置" in result or "⚠" in result


# ═══════════════════════════════════════════════════════════════════
# base64 编解码测试
# ═══════════════════════════════════════════════════════════════════

class TestBase64:
    """测试：Base64 编解码"""

    def test_encode(self):
        """编码应返回包含原始文本的字符串"""
        result = base64_encode("hello")
        assert "hello" in result
        assert "Base64" in result or "编码" in result

    def test_encode_chinese(self):
        """编码中文"""
        result = base64_encode("你好")
        assert "你好" in result

    def test_decode(self):
        """解码应还原原始文本"""
        result = base64_decode("aGVsbG8=")  # "hello" 的 Base64
        assert "hello" in result

    def test_invalid_base64(self):
        """非法 Base64 应给出错误提示"""
        result = base64_decode("!!!!不是base64!!!!")
        assert "⚠" in result or "失败" in result

    def test_roundtrip(self):
        """编码后解码，应该得到原文（往返测试）"""
        original = "Hello World 你好世界"
        encoded_result = base64_encode(original)
        # 从编码结果中提取实际的 Base64 字符串
        # 格式: '"..." 的 Base64 编码: XXXXX'
        b64_str = encoded_result.split(": ")[-1].strip()
        decoded_result = base64_decode(b64_str)
        assert original in decoded_result


# ═══════════════════════════════════════════════════════════════════
# generate_uuid 测试
# ═══════════════════════════════════════════════════════════════════

class TestGenerateUuid:
    """测试：UUID 生成"""

    def test_returns_string(self):
        """返回字符串"""
        result = generate_uuid()
        assert isinstance(result, str)

    def test_valid_uuid_format(self):
        """UUID 应该是 36 个字符（含 4 个连字符）"""
        result = generate_uuid()
        # UUID v4 格式: xxxxxxxx-xxxx-4xxx-xxxx-xxxxxxxxxxxx
        assert len(result) == 36, f"期望 36 字符，实际 {len(result)}: {result}"
        assert result.count("-") == 4

    def test_unique(self):
        """连续生成 10 个 UUID 应该互不相同"""
        uuids = [generate_uuid() for _ in range(10)]
        assert len(set(uuids)) == 10, "10 个 UUID 应该全部不同"


# ═══════════════════════════════════════════════════════════════════
# ToolRegistry 集成测试
# ═══════════════════════════════════════════════════════════════════

class TestToolRegistry:
    """测试：工具注册中心是否正确注册了所有 Phase 1 工具"""

    def test_all_tools_registered(self):
        """9 个 Phase 1 工具应该全部成功注册"""
        registry = ToolRegistry()
        registry.register(get_current_time)
        registry.register(get_weather)
        registry.register(calculator)
        registry.register(json_validate)
        registry.register(json_format)
        registry.register(get_env_var)
        registry.register(base64_encode)
        registry.register(base64_decode)
        registry.register(generate_uuid)

        assert len(registry) == 9, f"期望 9 个工具，实际 {len(registry)} 个"
        assert "get_current_time" in registry
        assert "get_weather" in registry
        assert "calculator" in registry
        assert "generate_uuid" in registry

    def test_registry_as_list(self):
        """as_list() 返回的工具列表应与注册数量一致"""
        registry = ToolRegistry()
        registry.register(get_current_time)
        registry.register(calculator)
        tools = registry.as_list()
        assert len(tools) == 2
