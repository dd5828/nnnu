"""E2E 夹具：塞一条「伴侣已被删掉」的 IM 会话（§7.11 补做 · 孤儿会话入口）。

start-backend.mjs 起后端之前调用；先跑迁移再写库，后端启动时 migrate 是幂等的。
删伴侣只删配置目录，聊天记录留在库里——这条会话模拟的正是那种状态。
"""

import asyncio
import sys
from pathlib import Path

from nnnu.services.sessions.db import Database
from nnnu.services.sessions.models import Message
from nnnu.services.sessions.schema import db_path, migrate
from nnnu.services.sessions.service import SessionManager


async def seed(data_root: Path) -> None:
    migrate(data_root)
    db = Database(db_path(data_root))
    await db.connect()
    try:
        manager = SessionManager(db)
        session = await manager.ensure_partner_session(
            "pt-deadbeef",
            "feishu:chat-e2e-orphan",
            channel="feishu",
            title="飞书 · 已删伴侣",
        )
        if not await manager.list_messages(session.id):
            await manager.append_message(
                Message.new(session_id=session.id, role="user", content="在吗")
            )
            await manager.append_message(
                Message.new(session_id=session.id, role="assistant", content="在，有事你说。")
            )
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(seed(Path(sys.argv[1]) / "data"))
