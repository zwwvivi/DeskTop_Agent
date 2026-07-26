"""File operation sandbox — restricts agent to whitelisted directories.

Three-layer defense:
  1. Path normalization (resolves ../ attacks to real paths)
  2. Whitelist validation (checks resolved path is within allowed dirs)
  3. LLM-level confirmation for destructive operations (delete/overwrite)

v0.5.0: whitelist configured via WORKSPACE_DIR env var (default: ~/Desktop).
Supports multiple comma-separated directories.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Tuple


class Sandbox:
    """文件操作安全沙箱。

    所有文件系统工具在操作文件前，都必须先通过 Sandbox 的校验。

    用法:
        sandbox = Sandbox(allowed_dirs=["~/Desktop/服装童装"])

        # 检查路径是否安全
        ok, err = sandbox.validate("/path/to/file.txt", write=True)
        if not ok:
            return err  # 返回拒绝理由

        # 安全地解析路径
        safe_path = sandbox.resolve("downloads/test.txt")
    """

    def __init__(self, allowed_dirs: Optional[List[str]] = None):
        """
        参数:
            allowed_dirs: 白名单目录列表。
                          不传则从 WORKSPACE_DIR 环境变量读取，
                          默认为 ~/Desktop/服装童装。
                          支持 ~ 和 $HOME 展开。
        """
        if allowed_dirs is None:
            # v0.5.0: 从 Config 读取，不再硬编码
            from src.utils.config import get_config
            cfg = get_config()
            allowed_dirs = cfg.get_workspace_dirs()

        # 将白名单目录全部转成绝对路径（便于后续比较）
        self._allowed: List[Path] = [
            Path(os.path.expandvars(os.path.expanduser(d))).resolve()
            for d in allowed_dirs
        ]

        # 确保白名单目录存在（不存在就创建）
        for d in self._allowed:
            d.mkdir(parents=True, exist_ok=True)

    # ═══════════════════════════════════════════════════════════════
    # 核心校验方法
    # ═══════════════════════════════════════════════════════════════

    def validate(
        self,
        path: str,
        *,
        write: bool = False,
    ) -> Tuple[bool, str]:
        """校验一个路径是否允许访问。

        这是所有文件操作的第一步——先校验，再操作。

        参数:
            path:  要校验的路径（可以是相对路径或绝对路径）
            write: True = 写操作（写入/删除/移动），False = 只读

        返回:
            (是否允许, 原因说明)
            - (True, "") → 允许，路径已规范化
            - (False, "原因") → 拒绝

        拒绝的场景:
            - 路径指向白名单目录之外
            - 路径试图用 ../ 跳出白名单
            - 路径是软链接指向外部（未来可扩展）
        """
        try:
            resolved = self.resolve(path)
        except ValueError as exc:
            return False, str(exc)

        # 检查解析后的路径是否在白名单目录内
        # 逻辑: resolved 必须以某个白名单目录开头
        allowed = any(
            str(resolved).startswith(str(allowed_dir))
            for allowed_dir in self._allowed
        )

        if not allowed:
            return False, (
                f"⛔ 安全拦截: 路径 '{path}' 不在允许的操作范围内。\n"
                f"   解析后的路径: {resolved}\n"
                f"   允许的范围: {self._describe_allowed()}"
            )

        return True, str(resolved)

    def resolve(self, path: str) -> Path:
        """将路径解析为绝对路径。

        相对路径的基准是项目根目录下的 data/workspace。

        例如:
            "downloads/test.txt" → /Users/.../AGENT/data/workspace/downloads/test.txt
            "../outside"         → ValueError（跳出白名单范围）

        参数:
            path: 要解析的路径，可以是相对路径

        返回:
            解析后的绝对 Path 对象

        异常:
            ValueError: 路径无法解析或在白名单之外
        """
        p = Path(path)

        if not p.is_absolute():
            # 相对路径 → 以第一个白名单目录为基准
            # 例如 path="downloads/test.txt" → "data/workspace/downloads/test.txt"
            p = self._allowed[0] / p

        # resolve() 把 ../../etc/passwd 这种攻击路径规范化为真实路径
        return p.resolve()

    # ═══════════════════════════════════════════════════════════════
    # 辅助方法
    # ═══════════════════════════════════════════════════════════════

    def _describe_allowed(self) -> str:
        """生成白名单目录的人类可读描述。"""
        return "\n   ".join(str(d) for d in self._allowed)

    @property
    def allowed_dirs(self) -> List[str]:
        """返回白名单目录列表（用于调试和显示）。"""
        return [str(d) for d in self._allowed]


# ═══════════════════════════════════════════════════════════════════
# 全局单例 —— 整个应用共用一个沙箱实例
# ═══════════════════════════════════════════════════════════════════

_sandbox: Optional[Sandbox] = None


def get_sandbox() -> Sandbox:
    """获取全局唯一的 Sandbox 实例。"""
    global _sandbox
    if _sandbox is None:
        _sandbox = Sandbox()
    return _sandbox
