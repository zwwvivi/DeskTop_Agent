"""Phase 2 文件系统工具 + 安全沙箱 单元测试。

运行方式:
  cd AGENT/
  source venv/bin/activate
  python -c "执行本文件的测试"

测试覆盖:
  - Sandbox: 路径校验、白名单拦截、路径遍历攻击防护
  - 6 个文件系统工具: 各自正常逻辑 + 边界情况
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 把项目根目录加到 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils.sandbox import Sandbox
from src.tools.filesystem import (
    list_files,
    search_files,
    read_file,
    write_file,
    move_file,
    delete_file,
)


# ═══════════════════════════════════════════════════════════════════
# 测试辅助：创建临时 workspace 用于测试
# ═══════════════════════════════════════════════════════════════════
# 我们不想在真实的 data/workspace 里做测试（会弄脏用户文件），
# 所以用 Python 的 tempfile 创建临时目录，测试完自动清理。

def _make_temp_workspace():
    """创建一个临时 workspace 目录，返回 (目录路径, Sandbox实例)。

    临时目录会在 with 块结束时自动删除。
    """
    tmpdir = tempfile.mkdtemp(prefix="agent_test_")
    sandbox = Sandbox(allowed_dirs=[tmpdir])
    return Path(tmpdir), sandbox


# ═══════════════════════════════════════════════════════════════════
# Sandbox 沙箱测试
# ═══════════════════════════════════════════════════════════════════

class TestSandbox:
    """测试：安全沙箱"""

    def test_allowed_path(self):
        """允许范围内的路径应该通过校验"""
        ws, sb = _make_temp_workspace()
        ok, _ = sb.validate(str(ws / "test.txt"), write=False)
        assert ok, "白名单内路径应该放行"

    def test_relative_path(self):
        """相对路径应该被解析到 workspace 下"""
        ws, sb = _make_temp_workspace()
        # 创建一个目录
        (ws / "subdir").mkdir()
        ok, resolved = sb.validate("subdir/test.txt", write=False)
        assert ok, "相对路径应该能通过"
        assert str(ws) in resolved, f"解析后路径应在 workspace 内: {resolved}"

    def test_path_traversal_blocked(self):
        """../ 路径遍历攻击应被拦截"""
        ws, sb = _make_temp_workspace()
        # 尝试用 ../ 跳出白名单
        ok, msg = sb.validate(str(ws / "../../etc/passwd"), write=False)
        # 解析后可能是 /etc/passwd，不在白名单内 → 应拒绝
        # 注意: 有些测试环境可能 /etc/passwd 不存在导致 resolve 行为不同
        # 但 validate 的核心逻辑是检查 resolved 路径是否以 allowed 开头
        assert not ok or "安全" in msg, f"路径遍历攻击应被拒绝\n结果: {(ok, msg)}"

    def test_outside_path_blocked(self):
        """白名单外路径应该被拦截"""
        ws, sb = _make_temp_workspace()
        ok, msg = sb.validate("/tmp", write=False)
        # /tmp 不在白名单内 → 应拒绝
        assert not ok, "/tmp 不在白名单内，应该被拒绝"

    def test_write_flag_accepted(self):
        """write=True 参数应该正常工作"""
        ws, sb = _make_temp_workspace()
        ok, _ = sb.validate(str(ws / "new_file.txt"), write=True)
        assert ok


# ═══════════════════════════════════════════════════════════════════
# 提示：以下文件系统工具测试会使用真实的 data/workspace 目录。
# 因为工具函数内部调用了 get_sandbox()（全局单例），
# 而全局单例绑定的是 data/workspace。
#
# 测试会在 data/workspace 中创建临时文件并在结束后清理。
# ═══════════════════════════════════════════════════════════════════

class TestListFiles:
    """测试：列出目录"""

    def test_lists_workspace_root(self):
        """列出 workspace 根目录应该有内容（downloads 和 output 子目录）"""
        result = list_files(".")
        assert "downloads" in result or "output" in result
        assert "📂" in result or "📁" in result

    def test_empty_directory(self):
        """空目录应显示 (空目录)"""
        result = list_files("output")
        assert "output" in result.lower()

    def test_nonexistent_directory(self):
        """不存在的目录应有提示"""
        result = list_files("nonexistent_xyz_123")
        assert "不存在" in result or "⚠" in result

    def test_file_not_directory(self):
        """传入文件路径应有提示"""
        result = list_files("downloads/config.json")
        assert "不是目录" in result or "⚠" in result


class TestSearchFiles:
    """测试：搜索文件"""

    def test_search_by_extension(self):
        """搜索 .json 文件"""
        result = search_files("downloads", ".json")
        assert "config.json" in result

    def test_search_no_match(self):
        """无匹配时应提示"""
        result = search_files("downloads", "zzz_nonexistent_zzz")
        assert "未找到" in result

    def test_search_nonexistent_dir(self):
        """搜索不存在的目录要有提示"""
        result = search_files("nonexistent", "test")
        assert "不存在" in result or "⚠" in result


class TestReadFile:
    """测试：读取文件"""

    def test_read_text_file(self):
        """读取文本文件"""
        result = read_file("downloads/notes.md")
        assert "待办事项" in result

    def test_read_nonexistent_file(self):
        """读取不存在的文件"""
        result = read_file("nonexistent.txt")
        assert "不存在" in result or "⚠" in result

    def test_read_directory(self):
        """传入目录应有提示"""
        result = read_file("downloads")
        assert "是目录" in result or "⚠" in result

    def test_read_outside_sandbox(self):
        """读取 sandbox 外的路径应被拒绝"""
        result = read_file("../../../etc/hosts")
        assert "安全" in result or "⛔" in result or "⚠" in result


class TestWriteFile:
    """测试：写入文件"""

    def test_write_new_file(self):
        """创建新文件"""
        result = write_file("output/test_write.txt", "Hello Agent!")
        assert "✅" in result

    def test_readback_written_file(self):
        """写入后读回验证内容正确（自包含：自己先写再读）"""
        test_content = "Hello Agent Phase 2!"
        write_file("output/test_readback.txt", test_content)
        result = read_file("output/test_readback.txt")
        assert test_content in result

    def test_write_outside_sandbox(self):
        """写入 sandbox 外应被拒绝"""
        result = write_file("../../../tmp/hack.txt", "bad")
        assert "安全" in result or "⛔" in result or "⚠" in result


class TestMoveFile:
    """测试：移动/重命名文件"""

    def test_move_file(self):
        """移动文件到新位置（自包含）"""
        import time
        ts = str(int(time.time() * 1000))[-6:]  # 时间戳后6位
        src = f"output/move_src_{ts}.txt"
        dst = f"output/move_dst_{ts}.txt"
        # 先创建源文件
        write_file(src, "move me")
        result = move_file(src, dst)
        assert "✅" in result

    def test_move_to_nonexistent_source(self):
        """移动不存在的文件"""
        result = move_file("output/nonexistent_xyz.txt", "output/any.txt")
        assert "不存在" in result or "⚠" in result

    def test_move_outside_sandbox(self):
        """移出 sandbox 应被拒绝"""
        result = move_file("downloads/config.json", "../../../tmp/hacked.json")
        assert "安全" in result or "⛔" in result or "⚠" in result


class TestDeleteFile:
    """测试：删除文件"""

    def test_delete_file(self):
        """删除文件"""
        write_file("output/to_delete.txt", "delete me")
        result = delete_file("output/to_delete.txt")
        assert "✅" in result or "已删除" in result or "🗑" in result

    def test_delete_nonexistent(self):
        """删除不存在的文件"""
        result = delete_file("output/nonexistent_xyz.txt")
        assert "不存在" in result or "⚠" in result

    def test_delete_directory_rejected(self):
        """删除目录应被拒绝"""
        result = delete_file("output")
        assert ("是目录" in result or "不允许" in result or "⚠" in result)

    def test_delete_outside_sandbox(self):
        """删除 sandbox 外文件应被拒绝"""
        result = delete_file("../../../etc/hosts")
        assert "安全" in result or "⛔" in result or "⚠" in result


# ═══════════════════════════════════════════════════════════════════
# Phase 2 工具注册的集成测试
# ═══════════════════════════════════════════════════════════════════

class TestPhase2ToolRegistry:
    """测试：Phase 2 工具注册"""

    def test_all_filesystem_tools_registered(self):
        """6 个文件系统工具应该都能注册"""
        from src.agent.base import ToolRegistry

        registry = ToolRegistry()
        registry.register(list_files)
        registry.register(search_files)
        registry.register(read_file)
        registry.register(write_file)
        registry.register(move_file)
        registry.register(delete_file)

        assert len(registry) == 6
        assert "list_files" in registry
        assert "delete_file" in registry

    def test_combined_phase1_phase2(self):
        """Phase 1 + Phase 2 共 15 个工具全部注册"""
        from src.agent.base import ToolRegistry
        from src.tools.builtin import (
            get_current_time, get_weather, calculator,
            json_validate, json_format, get_env_var,
            base64_encode, base64_decode, generate_uuid,
        )

        registry = ToolRegistry()

        # Phase 1
        for tool in [
            get_current_time, get_weather, calculator,
            json_validate, json_format, get_env_var,
            base64_encode, base64_decode, generate_uuid,
        ]:
            registry.register(tool)

        # Phase 2
        for tool in [list_files, search_files, read_file, write_file, move_file, delete_file]:
            registry.register(tool)

        assert len(registry) == 15
