"""问答风格预设 API（§7.1）：列出内置风格与提示词，前端可改写每个风格的提示词要求。

- GET    `/api/v1/personas`：内置风格列表（当前生效文本 / 默认文本 / 是否已覆盖）；
- PUT    `/api/v1/personas/{persona_id}`：保存中英提示词覆盖；
- DELETE `/api/v1/personas/{persona_id}`：清除覆盖，恢复默认提示词。
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from nnnu.services import personas as persona_service
from nnnu.services.audit import audit_log

router = APIRouter()


class PersonaPromptBody(BaseModel):
    text_zh: str = ""
    text_en: str = ""


def _error(status: int, code: str, message: str) -> JSONResponse:
    """§9.1 统一错误信封。"""
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "recoverable": False}},
    )


@router.get("/api/v1/personas")
async def list_personas():
    return {"personas": [item.model_dump() for item in persona_service.list_personas()]}


@router.put("/api/v1/personas/{persona_id}")
async def update_persona_prompt(persona_id: str, body: PersonaPromptBody):
    try:
        item = persona_service.set_prompt(persona_id, text_zh=body.text_zh, text_en=body.text_en)
    except persona_service.PersonaError as exc:
        return _error(422, "invalid_persona", str(exc))
    audit_log("persona_prompt_update", persona=persona_id)
    return item.model_dump()


@router.delete("/api/v1/personas/{persona_id}")
async def reset_persona_prompt(persona_id: str):
    try:
        item = persona_service.reset_prompt(persona_id)
    except persona_service.PersonaError as exc:
        return _error(422, "invalid_persona", str(exc))
    audit_log("persona_prompt_reset", persona=persona_id)
    return item.model_dump()
