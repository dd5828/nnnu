"""首页推荐 API（§7.21）：输入框下面三条「接下来值得探索什么」。

- GET  `/api/v1/dashboard/suggestions`：立即返回缓存（过期则后台重生成）；
- POST `/api/v1/dashboard/suggestions/refresh`：手动换一批，同步生成。

生成算法与缓存规则在 `services/suggestions.py`。
"""

from fastapi import APIRouter, Request

from nnnu.services import suggestions

router = APIRouter()


@router.get("/api/v1/dashboard/suggestions")
async def get_dashboard_suggestions(http_request: Request):
    return await suggestions.get_suggestions(http_request.app.state)


@router.post("/api/v1/dashboard/suggestions/refresh")
async def refresh_dashboard_suggestions(http_request: Request):
    result = await suggestions.refresh_suggestions(http_request.app.state)
    return {**result.to_dict(), "stale": False}
