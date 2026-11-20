"""工作区根解析：网页主线与伴侣共用一套「根目录」约定。

默认根是 `data/user/workspace/`；伴侣回合由 `TurnRequest.config["workspace_root"]`
带自己的 `data/partners/<id>/workspace/`。文件工具、沙箱、图像生成都从这里取根，
避免每个入口各写一遍路径。

配置值只接受 data 目录内的路径（fail-closed）：目前它由服务端写入，但工具层
不能因为「上层没出错」就无条件信任一个任意路径。
"""

from pathlib import Path

from nnnu.runtime import home


class WorkspaceError(ValueError):
    """配置的工作区根不合法（不在 data 目录内）。"""


def default_workspace_root() -> Path:
    """网页主线的工作区（§8.1 目录树）。"""
    return home.get_data_root() / "user" / "workspace"


def resolve_workspace_root(configured: str | Path | None) -> Path:
    """把回合配置里的 workspace_root 归一化成绝对路径；空值走默认根。"""
    if not configured:
        return default_workspace_root().resolve()
    root = Path(configured).expanduser().resolve()
    data_root = home.get_data_root().resolve()
    try:
        root.relative_to(data_root)
    except ValueError:
        raise WorkspaceError(f"workspace_root 越界：{str(configured)!r} 不在 data 目录内") from None
    return root


__all__ = ["WorkspaceError", "default_workspace_root", "resolve_workspace_root"]
