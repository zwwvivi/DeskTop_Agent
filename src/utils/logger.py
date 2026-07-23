"""结构化日志 —— 统一管理程序的日志输出。

═══════════════════════════════════════════════════════════════════════════════
初 学 者 必 读
═══════════════════════════════════════════════════════════════════════════════

这个模块封装了 Python 标准库的 logging 模块，提供统一的日志格式。

为什么不用 print() 而用 logging？
  print() 的问题：
    ❌ 无法区分严重程度（调试信息 vs 致命错误混在一起）
    ❌ 无法按级别过滤（想看细节时看不了，不想看时关不掉）
    ❌ 没有时间戳，出问题时不知道什么时候发生的
    ❌ 输出到 stdout，和正常输出混在一起

  logging 的优势：
    ✅ 分级别：DEBUG < INFO < WARNING < ERROR < CRITICAL
    ✅ 可配置：修改 LOG_LEVEL 环境变量就能控制显示哪些
    ✅ 带时间戳：每条日志都有精确到秒的时间
    ✅ 带模块名：知道每条日志是从哪个模块打的
    ✅ 可以输出到文件（本框架没做，但很容易扩展）

日志级别的含义：
  DEBUG    — 最详细，包括变量值、中间状态（开发调试时用）
  INFO     — 关键流程节点，如"LLM 初始化完成"（默认级别）
  WARNING  — 异常但不致命的情况，如"工具被覆盖了"
  ERROR    — 出错了，但程序还能继续运行
  CRITICAL — 严重错误，程序无法继续

使用示例:
    from src.utils.logger import get_logger
    logger = get_logger(__name__)  # __name__ = 当前模块名
    logger.info("Agent 启动成功")
    logger.debug("收到的消息: %s", msg)   # DEBUG 级别，默认不显示
    logger.error("调用 LLM 失败: %s", e)  # ERROR 级别，始终显示

日志格式说明:
    2026-07-20 14:30:00 [INFO   ] agent.runner | Agent graph compiled (3 tools)
    ────────────────  ────────   ────────────   ────────────────────────────
        时间戳         日志级别    模块名             日志内容
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import sys
from typing import Optional

# ---------------------------------------------------------------------------
# 默认格式
# ---------------------------------------------------------------------------
# %(asctime)s  → 时间戳
# %(levelname)-7s → 日志级别（左对齐占 7 个字符）
# %(name)s     → logger 名称（通常用模块路径作为名称）
# %(message)s  → 实际日志内容
DEFAULT_FMT = "%(asctime)s [%(levelname)-7s] %(name)s | %(message)s"
DATE_FMT = "%Y-%m-%d %H:%M:%S"


def setup_logger(
    name: str = "agent",
    level: Optional[str] = None,
    *,
    fmt: str = DEFAULT_FMT,
    datefmt: str = DATE_FMT,
    stream: Optional[object] = None,
) -> logging.Logger:
    """创建并配置一个 Logger 实例。

    参数:
        name:    Logger 名称。用 __name__ 可以自动获得模块路径。
                例如在 src/agent/base.py 中调用 setup_logger(__name__)
                → logger 名称为 "src.agent.base"
        level:   日志级别: "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
                不传则默认 "INFO"
        fmt:     日志格式字符串
        datefmt: 时间戳格式
        stream:  输出目标（默认 sys.stdout = 终端）

    返回:
        配置好的 logging.Logger 对象

    注意:
        如果同一个 name 的 logger 已经配置过，不会再重复添加 handler。
        这意味着你可以多次调用 setup_logger(__name__)，不会产生重复日志。
    """
    logger = logging.getLogger(name)

    # 避免重复配置——如果已有 handler，直接返回
    if logger.handlers:
        return logger

    if level is None:
        level = "INFO"

    # 设置日志级别。getattr 把字符串 "DEBUG" 转成 logging.DEBUG 常量
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # propagate = False → 日志不会向上冒泡到 root logger
    # 这可以避免其他库的日志混进来
    logger.propagate = False

    # 创建 handler —— 决定日志输出到哪里（这里是终端）
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(logging.Formatter(fmt, datefmt=datefmt))
    logger.addHandler(handler)

    return logger


def get_logger(name: str = "agent") -> logging.Logger:
    """获取一个 Logger（如果已存在则复用，否则创建一个默认配置的）。

    和 setup_logger() 的区别:
      - setup_logger() 会重新配置格式/级别
      - get_logger()    只是取一个已有的 logger，没有就建一个默认的

    推荐用法（每个模块顶部）:
        from src.utils.logger import get_logger
        logger = get_logger(__name__)
    """
    logger = logging.getLogger(name)
    if not logger.handlers:
        return setup_logger(name)
    return logger
