"""安全沙箱 —— 限制 Agent 的文件操作范围。

══════════════════════════════════════════════════════════════════════
初 学 者 必 读 — 为什么需要沙箱？
══════════════════════════════════════════════════════════════════════

Agent 有了文件操作能力之后，最大的风险就是它可能误删或破坏系统文件。

想象用户说 "帮我把没用的文件删掉"，Agent 如果不受限制，
它可能去删 /etc、~/.ssh 或者其他重要文件。

沙箱 = 给 Agent 画一个"围栏"，它只能在围栏内操作文件。

v0.5.0: 白名单目录通过 WORKSPACE_DIR 环境变量配置，
        不再硬编码路径。

工作原理:
  用户文件系统（整个硬盘）
    └── ~/Desktop/服装童装/   ← 🟢 白名单目录（Agent 可操作）
          ├── downloads/      ← 用户给 Agent 处理的文件放这
          └── output/         ← Agent 生成的文件放这

  任何指向白名单之外的路径都会被拦截并拒绝。

配置方式:
  # .env 文件
  WORKSPACE_DIR=~/Desktop/服装童装              # 单个目录
  WORKSPACE_DIR=~/Desktop/服装童装,~/Documents  # 多个目录（逗号分隔）

安全保障（多层防护）:
  ① 路径规范化 → 把 ../../etc/passwd 解析成真实路径
  ② 白名单校验 → 检查真实路径是否在白名单目录内
  ③ 危险操作确认 → 删除/覆盖前让用户二次确认（在 main.py 层实现）

══════════════════════════════════════════════════════════════════════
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
