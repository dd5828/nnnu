"""学情分析 API：总览 + 路径进度 + 知识点/题型/难度维度 + 薄弱点排行 + 错因分布 + AI 诊断。

- GET  `/api/v1/analytics/learning`：确定性统计（零 LLM）+ 已缓存诊断（过期标 stale）；
- POST `/api/v1/analytics/learning/diagnosis`：按当前统计现生成诊断并落缓存。

统计与诊断逻辑在 `services/learning/analytics.py`。
"""

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from nnnu.services.learning import analytics

logger = logging.getLogger(__name__)

router = APIRouter()


def _error(status: int, code: str, message: str, *, recoverable: bool = False) -> JSONResponse:
    """§9.1 统一错误信封 {error:{code,message,recoverable}}。"""
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "recoverable": recoverable}},
    )


@router.get("/api/v1/analytics/learning")
async def get_learning_analytics(http_request: Request):
    report = await analytics.get_report(http_request.app.state.db)
    return report.model_dump()


@router.post("/api/v1/analytics/learning/diagnosis")
async def generate_learning_diagnosis(http_request: Request):
    try:
        diagnosis = await analytics.generate_diagnosis(http_request.app.state.db)
    except analytics.AnalyticsError as exc:
        if exc.code == "no_data":
            return _error(422, exc.code, str(exc))
        if exc.code == "llm_output_invalid":
            return _error(502, exc.code, str(exc), recoverable=True)
        return _error(503, exc.code, str(exc), recoverable=True)
    except Exception as exc:
        logger.exception("学情诊断生成失败")
        return _error(503, "llm_unavailable", f"学情诊断生成失败：{exc}", recoverable=True)
    return diagnosis.model_dump()
