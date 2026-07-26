"""Phase 1 built-in tools — CLI assistant basics (9 tools)."""

from __future__ import annotations

import base64
import datetime
import json
import os
import re
import uuid
from typing import Any


def get_current_time() -> str:
    """Get current date and time in ISO 8601 format."""
    return datetime.datetime.now().isoformat(timespec="seconds")


# Simulated weather database (replace with real API in the future)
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
    """Query weather for a Chinese city (simulated data)."""
    if city in _WEATHER_DB:
        return f"{city}: {_WEATHER_DB[city]}"

    city_clean = city.rstrip("市")
    if city_clean in _WEATHER_DB:
        return f"{city_clean}: {_WEATHER_DB[city_clean]}"

    supported = "、".join(sorted(_WEATHER_DB.keys()))
    return f"⚠️  No weather data for {city}.\nSupported cities: {supported}"


def calculator(expression: str) -> str:
    """Safely evaluate a mathematical expression. Only digits/operators/parentheses allowed.

    Security: sanitizes input with a strict allowlist, then runs eval with __builtins__={}
    to prevent code injection. Supports + - * / ** % // () and ^ (auto-converted to **).
    """
    expr = expression.replace(" ", "")
    if not expr:
        return "⚠️  Please enter a math expression, e.g. 2 + 3 * 4"

    illegal = re.findall(r"[^0-9+\-*/%.()^]", expr)
    if illegal:
        return f"⚠️  Expression contains illegal characters: {', '.join(set(illegal))}"

    expr = expr.replace("^", "**")

    try:
        result = eval(expr, {"__builtins__": {}})
    except ZeroDivisionError:
        return "⚠️  Division by zero"
    except SyntaxError:
        return f"⚠️  Syntax error: {expression}"
    except Exception as exc:
        return f"⚠️  Calculation error: {exc}"

    if isinstance(result, float):
        if result == int(result):
            result = int(result)
        else:
            result = round(result, 10)

    return f"{expression.strip()} = {result}"


def json_validate(json_string: str) -> str:
    """Validate a JSON string and show its structure summary."""
    try:
        data = json.loads(json_string)
    except json.JSONDecodeError as exc:
        return f"❌ Invalid JSON: {exc}"

    if isinstance(data, dict):
        return f"✅ Valid JSON object, keys: {list(data.keys())[:20]}"
    if isinstance(data, list):
        return f"✅ Valid JSON array, {len(data)} elements"
    return f"✅ Valid JSON value, type: {type(data).__name__}"


def json_format(json_string: str) -> str:
    """Pretty-print a JSON string with 2-space indentation."""
    try:
        data = json.loads(json_string)
        formatted = json.dumps(data, indent=2, ensure_ascii=False)
        return f"✅ Formatted:\n{formatted}"
    except json.JSONDecodeError as exc:
        return f"❌ Not valid JSON: {exc}"


def get_env_var(name: str) -> str:
    """Read a system environment variable (safe subset only).

    Allowed: PATH, HOME, USER, SHELL, LANG, TERM, PYTHON*.
    Blocked: anything containing KEY, SECRET, TOKEN, PASSWORD.
    """
    upper = name.upper()
    safe_prefixes = ("PATH", "HOME", "USER", "SHELL", "LANG", "TERM", "PYTHON")
    is_safe = upper.startswith(safe_prefixes)
    has_sensitive = any(kw in upper for kw in ("KEY", "SECRET", "TOKEN", "PASSWORD"))

    if not (is_safe and not has_sensitive):
        return f"⚠️  Reading '{name}' is not allowed for security reasons"

    value = os.getenv(name)
    if value is None:
        return f"Environment variable '{name}' is not set"
    return value


def base64_encode(text: str) -> str:
    """Base64-encode a text string."""
    encoded_bytes = base64.b64encode(text.encode("utf-8"))
    return f'"{text}" Base64 encoded: {encoded_bytes.decode("utf-8")}'


def base64_decode(encoded_text: str) -> str:
    """Base64-decode a string."""
    try:
        decoded_bytes = base64.b64decode(encoded_text.encode("utf-8"))
        return f'"{encoded_text}" decoded: {decoded_bytes.decode("utf-8")}'
    except Exception as exc:
        return f"⚠️  Decode failed: not a valid Base64 string ({exc})"


def generate_uuid() -> str:
    """Generate a random UUID v4."""
    return str(uuid.uuid4())
