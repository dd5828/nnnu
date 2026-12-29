"""FastAPI 应用装配：lifespan 引导、中间件、路由挂载与运行时依赖注入。

app.state.db / app.state.runtime：lifespan 创建（测试隔离天然），
路由经 request.app.state 取用——不搞模块级单例。
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from nnnu import __version__
from nnnu.api.routers import (
    agents,
    analytics,
    attachments,
    book,
    chat,
    cli_apps,
    co_writer,
    cost,
    dashboard,
    external_libs,
    github_sources,
    health,
    knowledge,
    learning,
    mcp,
    memory,
    notebooks,
    partners,
    personas,
    plugins,
    questions,
    renders,
    research,
    sessions,
    settings,
    skills,
    unified_ws,
)
from nnnu.api.security import configured_cors_origins, is_loopback_origin
from nnnu.runtime import bootstrap

logger = logging.getLogger(__name__)


def _check_prompt_parity() -> None:
    """启动校验提示词中英键集合一致（§10.1），差异仅告警。"""
    from nnnu.services.i18n.prompts import get_prompt_manager

    for issue in get_prompt_manager().check_parity():
        logger.warning("提示词中英不一致: %s", issue)


def create_app() -> FastAPI:
    """应用工厂：装配 lifespan、中间件与路由。"""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # 目录树自举失败不阻断（后续步骤各自降级）
        try:
            bootstrap.ensure_bootstrap()
        except Exception:
            logger.exception("启动步骤 bootstrap 失败，继续启动")
        non_loopback = [o for o in configured_cors_origins() if not is_loopback_origin(o)]
        if non_loopback:
            logger.warning(
                "CORS 允许非本机来源 %s：nnnu 是无登录的单用户工作台，对外暴露前请加反向代理访问控制",
                non_loopback,
            )
        # schema 迁移是硬步骤（§8.4）：失败中止启动，绝不静默丢数据
        from nnnu.runtime import home as runtime_home
        from nnnu.services.sessions import schema

        schema.migrate(runtime_home.get_data_root())
        # 其余子系统单独 try/except：单个失败不阻断启动
        for step, func in (
            ("registry", bootstrap.register_builtins),
            ("logging", bootstrap.configure_logging),
            ("prompt-parity", _check_prompt_parity),
        ):
            try:
                func()
            except Exception:
                logger.exception("启动步骤 %s 失败，继续启动", step)
        # 运行时装配：数据库 + 会话/成本服务 + 编排器 + TurnRuntime（§6.5 唯一收敛点）
        from nnnu.co_writer.service import CoWriterService, set_co_writer_service
        from nnnu.runtime.orchestrator import ChatOrchestrator
        from nnnu.runtime.registry.capability_registry import get_capability_registry
        from nnnu.runtime.registry.tool_registry import get_tool_registry
        from nnnu.runtime.turn_runtime import TurnRequest, TurnRuntimeManager
        from nnnu.services.agents.imports import AgentImportService, set_agent_import_service
        from nnnu.services.agents.service import AgentService, set_agent_service
        from nnnu.services.cost.service import CostService
        from nnnu.services.files.service import AttachmentsService
        from nnnu.services.learning.service import LearningService, set_learning_service
        from nnnu.services.notebooks.service import NotebookService, set_notebook_service
        from nnnu.services.partners.channels.feishu import FeishuAdapter
        from nnnu.services.partners.channels.qq import QQAdapter
        from nnnu.services.partners.channels.weixin import WeixinAdapter
        from nnnu.services.partners.runtime import PartnerRuntime, set_partner_runtime
        from nnnu.services.partners.service import PartnerService, set_partner_service
        from nnnu.services.question_bank.service import QuestionBankService, set_question_bank
        from nnnu.services.research.service import ResearchService, set_research_service
        from nnnu.services.sessions.db import Database
        from nnnu.services.sessions.schema import db_path
        from nnnu.services.sessions.service import SessionManager
        from nnnu.services.skills.service import SkillService, set_skill_service

        db = Database(db_path(runtime_home.get_data_root()))
        await db.connect()
        session_manager = SessionManager(db)
        cost_service = CostService(db)
        # 记忆（§7.10）：编排器埋点（L1Sink）+ 整合入口；先跑启动恢复再装机
        # （上次进程死在整合中途的 run 记 interrupted）
        from nnnu.services.memory.service import MemoryService, set_memory_service

        memory_service = MemoryService(runtime_home.get_data_root())
        memory_service.recover_interrupted()
        set_memory_service(memory_service)
        _app.state.memory = memory_service
        orchestrator = ChatOrchestrator(
            capabilities=get_capability_registry(),
            tools=get_tool_registry(),
            l1_sink=memory_service,
        )
        _app.state.db = db
        _app.state.attachments = AttachmentsService(db, runtime_home.get_data_root())
        # 笔记本（§7.15）：单例给 write_note/list_notebook 工具与 @ 引用解析用
        notebooks_service = NotebookService(db)
        set_notebook_service(notebooks_service)
        _app.state.notebooks = notebooks_service
        # 技能（§7.16，schema v15）：skills_meta + data/user/skills/；单例给挂载门与
        # read_skill 工具用，路由取 app.state
        skills_service = SkillService(db)
        set_skill_service(skills_service)
        _app.state.skills = skills_service
        # 子代理（§7.12，schema v16）：连接配置在磁盘上（data/user/agents/），路由用它
        # 做增删查探活；单例给 `consult_subagent` 的挂载门与咨询工具用——一条连接都没有
        # 就不挂这个工具，别把「没配」变成模型每次都能看见的一个空工具
        agents_service = AgentService()
        set_agent_service(agents_service)
        _app.state.agents = agents_service
        # Partner 伴侣（§7.11 P13，schema v18）：配置在 data/partners/<id>/，
        # 渠道密钥在 user-secrets；单例给路由与后续 IM 入站共用
        partners_service = PartnerService()
        set_partner_service(partners_service)
        _app.state.partners = partners_service
        # 导入的历史会话（§7.12 第三刀）：库里记元数据、正文在 user/agents/imports/；
        # 它要一个 DB（连接配置那边不用库，这份用），所以是独立的一个服务
        imports_service = AgentImportService(db)
        set_agent_import_service(imports_service)
        _app.state.agent_imports = imports_service
        # Co-Writer（§7.13）：正文文件 + 元数据表（v13）；待确认编辑只在内存，
        # 单例给路由取用（其余子系统若要读文档走 get_co_writer_service）
        co_writer_service = CoWriterService(db, data_root=runtime_home.get_data_root())
        set_co_writer_service(co_writer_service)
        _app.state.co_writer = co_writer_service
        # MCP（§7.17）：连接外部 MCP 服务器并把它们的工具注册进工具表。`start()`
        # 不等待连接——连服务器是网络动作，能磨掉整个连接超时，启动流程不陪它等
        # （连上多少是多少，界面上能看状态、能重试）
        from nnnu.services.mcp.manager import MCPConnectionManager, set_mcp_manager

        mcp_manager = MCPConnectionManager()
        set_mcp_manager(mcp_manager)
        _app.state.mcp = mcp_manager
        try:
            await mcp_manager.start()
        except Exception:  # 连不上不该拦住应用启动
            logger.exception("MCP 管理器启动失败，继续启动")
        # 题库（§7.4）：单例给出题能力/工具用，app.state 给路由用；成本服务同理
        # （判分端点要写 usage_records，之前只塞进了 TurnRuntimeManager）
        questions_service = QuestionBankService(db)
        set_question_bank(questions_service)
        _app.state.questions = questions_service
        _app.state.cost = cost_service
        # 学习路径（§7.5）：掌握工具/能力取单例，路由取 app.state
        learning_service = LearningService(db)
        set_learning_service(learning_service)
        _app.state.learning = learning_service
        # 深度研究（§7.6）：能力层要取仓储读写大纲，路由取 app.state
        research_service = ResearchService(db)
        set_research_service(research_service)
        _app.state.research = research_service
        _app.state.runtime = TurnRuntimeManager(
            sessions=session_manager, costs=cost_service, orchestrator=orchestrator
        )
        # Partner 入站收敛点（§7.11 P13）：渠道适配器把标准化的消息交给它，
        # 它复用同一条 TurnRuntime 回合链路；渠道适配器在后续装配时 register。
        partner_runtime = PartnerRuntime(
            runtime=_app.state.runtime,
            sessions=session_manager,
            partners=partners_service,
        )
        set_partner_runtime(partner_runtime)
        _app.state.partner_runtime = partner_runtime
        # 飞书走 webhook：适配器只负责解析/发消息，事件由路由转进来
        feishu_adapter = FeishuAdapter(runtime=partner_runtime, partners=partners_service)
        partner_runtime.register_adapter(feishu_adapter)
        _app.state.feishu_adapter = feishu_adapter
        # QQ 走 NapCat 反向 WS：连接由 WebSocket 路由交进来，适配器登记后收发共用
        qq_adapter = QQAdapter(runtime=partner_runtime, partners=partners_service)
        partner_runtime.register_adapter(qq_adapter)
        _app.state.qq_adapter = qq_adapter
        # 微信走 iLink：扫码拿 bot_token 落密钥文件，之后后台长轮询收私聊。
        # 启动时只给「已登录且启用」的伴侣拉轮询，不联网等任何一人
        weixin_adapter = WeixinAdapter(runtime=partner_runtime, partners=partners_service)
        partner_runtime.register_adapter(weixin_adapter)
        _app.state.weixin_adapter = weixin_adapter
        weixin_adapter.start()
        # cron 调度：到点任务以新回合执行（§7.2），装配进 app.state 供工具层取用
        from nnnu.services.cron.scheduler import CronService, set_cron_service

        cron_service = CronService(db)
        set_cron_service(cron_service)

        async def cron_executor(job) -> str:
            # 能力跟着任务绑定的会话走：挂在解题会话上的定时任务不该跑成聊天
            request = TurnRequest(
                message=job.prompt,
                session_id=job.session_id,
                capability=await _app.state.runtime.session_capability(job.session_id),
            )
            try:
                await _app.state.runtime.start_turn(request)
                return "ok"
            except Exception as exc:
                return f"error: {exc}"

        cron_service.set_executor(cron_executor)
        await cron_service.start()
        _app.state.cron = cron_service
        # 知识库（§7.9）：嵌入服务 + KB 服务装配进单例与 app.state，
        # 启动时 recover_stale 收掉上次进程留下的半成品构建（幂等）
        from nnnu.services.embedding.service import (
            EmbeddingService,
            set_embedding_service,
        )
        from nnnu.services.knowledge.service import KBService, set_kb_service

        data_root = runtime_home.get_data_root()
        embedding = EmbeddingService()
        set_embedding_service(embedding)
        kb_service = KBService(data_root, embedder=embedding)
        set_kb_service(kb_service)
        _app.state.kb = kb_service
        try:
            await kb_service.recover_stale()
        except Exception:  # 恢复失败不该拦住启动：库各自的 manifest 仍是权威
            logger.exception("知识库启动恢复失败，继续启动")
        # GitHub 源定时同步（§7.9 P14）：后台循环自己看每个源的间隔是否到期；
        # 首轮延迟 30s，别和启动恢复/第一批用户请求抢网络
        from nnnu.services.github_source.service import GithubSourceService

        github_source_service = GithubSourceService(kb_service)
        github_source_service.start()
        _app.state.github_sources = github_source_service
        # 外部库（§7.9 P14）：Obsidian 挂载清单、IMA 客户端、MarginNote 接收库。
        # 三者都不在启动时联网/扫盘：路由和挂载门按需读，配好/挂好才给模型工具
        from nnnu.services.external_libs.ima import ImaService, set_ima_service
        from nnnu.services.external_libs.marginnote import (
            MarginNoteService,
            set_marginnote_service,
        )
        from nnnu.services.external_libs.obsidian import (
            ObsidianService,
            set_obsidian_service,
        )

        obsidian_service = ObsidianService(data_root)
        set_obsidian_service(obsidian_service)
        _app.state.obsidian = obsidian_service
        ima_service = ImaService()
        set_ima_service(ima_service)
        _app.state.ima = ima_service
        marginnote_service = MarginNoteService(data_root)
        set_marginnote_service(marginnote_service)
        _app.state.marginnote = marginnote_service
        # 可视化/动画（§7.7/§7.8）：产物存储给路由下载用，渲染服务给能力层取用；
        # NNNU_MANIM_MOCK=1 时装配假渲染器（测试与 E2E），否则真 Manim 渲染器
        from nnnu.services.render.artifacts import RenderStore
        from nnnu.services.render.service import build_render_service, set_render_service

        render_store = RenderStore(data_root)
        _app.state.renders = render_store
        set_render_service(build_render_service(render_store))
        # Book 活书引擎（§7.14）：素材 → spine → 编译 → 阅读。编译任务是进程内长任务，
        # 启动时 recover（上次没跑完的改回可续），关停先收编任务再关库
        from nnnu.book.service import BookService, set_book_service

        book_service = BookService(
            db,
            kb=kb_service,
            notebooks=notebooks_service,
            questions=questions_service,
            sessions=session_manager,
            cost=cost_service,
        )
        set_book_service(book_service)
        _app.state.book = book_service
        await book_service.recover_compile()
        yield
        # MCP 先收：连接任务是外部进程/长连接的持有者，先断开再关库关日志
        try:
            await mcp_manager.shutdown()
        except Exception:
            logger.exception("MCP 关停失败")
        set_mcp_manager(None)
        await book_service.shutdown()
        set_book_service(None)
        await memory_service.shutdown()
        set_memory_service(None)
        await github_source_service.stop()
        set_obsidian_service(None)
        set_ima_service(None)
        set_marginnote_service(None)
        await kb_service.shutdown()
        set_kb_service(None)
        set_embedding_service(None)
        set_question_bank(None)
        set_notebook_service(None)
        set_skill_service(None)
        set_agent_service(None)
        set_agent_import_service(None)
        partner_runtime_on_shutdown = getattr(_app.state, "partner_runtime", None)
        if partner_runtime_on_shutdown is not None:
            await partner_runtime_on_shutdown.close()
        set_partner_runtime(None)
        set_partner_service(None)
        set_co_writer_service(None)
        set_learning_service(None)
        set_research_service(None)
        set_render_service(None)
        await embedding.aclose()
        await cron_service.stop()
        await db.close()

    app = FastAPI(
        title="nnnu API",
        version=__version__,
        lifespan=lifespan,
        redirect_slashes=False,
    )

    @app.exception_handler(Exception)
    async def json_error_boundary(_request: Request, exc: Exception) -> JSONResponse:
        """未捕获异常统一 500 JSON 信封；经异常中间件返回才能带 CORS 头。"""
        logger.exception("未处理异常")
        return JSONResponse(
            status_code=500,
            content={
                "error": {"code": "internal_error", "message": str(exc), "recoverable": False}
            },
        )

    # 中间件顺序：CORS 在最外层，500 响应也能带上允许头。来源读设置区
    # network.cors_origins（effect=restart，重启后端生效；每次 create_app 现读）
    app.add_middleware(
        CORSMiddleware,
        allow_origins=configured_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(settings.router)
    app.include_router(dashboard.router)
    app.include_router(analytics.router)
    app.include_router(attachments.router)
    app.include_router(knowledge.router)
    app.include_router(github_sources.router)
    app.include_router(external_libs.router)
    app.include_router(notebooks.router)
    app.include_router(skills.router)
    app.include_router(mcp.router)
    app.include_router(cli_apps.router)
    app.include_router(agents.router)
    app.include_router(partners.router)
    app.include_router(co_writer.router)
    app.include_router(book.router)
    app.include_router(questions.router)
    app.include_router(learning.router)
    app.include_router(research.router)
    app.include_router(memory.router)
    app.include_router(renders.router)
    app.include_router(plugins.router)
    app.include_router(chat.router)
    app.include_router(sessions.router)
    app.include_router(personas.router)
    app.include_router(cost.router)
    app.include_router(unified_ws.router)
    return app


# 模块级实例：uvicorn 字符串导入（reload 模式必需）与容器入口使用；
# 测试走 create_app() 工厂以隔离 lifespan
app = create_app()
