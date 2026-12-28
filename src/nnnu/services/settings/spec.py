"""设置 spec：字段级声明式定义。

P0 最小集三区（appearance/network/system）；P2 加 models（§7.19 模型卡片）；
P4 补 models 区的 embedding 三件套与 kb 区（切块/批量/解析引擎）；P8 加 memory 区
（三层记忆的阈值/预算/体量，§7.10）；P11 加 skills 区（技能市场远程目录 URL，§7.16）；
首页推荐加 starters 区（生成推荐时给模型看多少条最近活动，对齐上游 §7.21）。
每字段带类型、默认值、生效方式（instant|restart|reindex）与 i18n 键——表单自动
渲染直接消费本表。secret 类型不进设置 JSON（§5 配置铁律：密钥只进
user-secrets 目录），明文只在草稿提交时经服务层转运一次。

"reindex" 语义：改了不影响正在跑的检索，但已有索引不会自己变——要重建才对得上
（前端据此提示「需要重建索引」，重建入口在知识中心）。
"""

from dataclasses import dataclass
from typing import Any, Literal

from nnnu.services.llm.provider_registry import build_registry

Effect = Literal["instant", "restart", "reindex"]


@dataclass(frozen=True, slots=True)
class SettingField:
    key: str
    type: str  # "string" | "int" | "float" | "bool" | "choice" | "string_list" | "secret"
    default: Any
    label_key: str  # 前端 locales 键
    effect: Effect = "instant"
    choices: tuple[str, ...] | None = None
    description_key: str = ""
    # 数值字段的取值区间（None = 不限制）
    min_value: float | None = None
    max_value: float | None = None
    # secret 字段专属：user-secrets 域与槽位（槽名取同区某个字段的值；固定槽位用
    # secret_slot，优先于 secret_slot_of，给 IMA 这种一个账号两把钥匙的场景）
    secret_domain: str = "llm"
    secret_slot_of: str = "provider"
    secret_slot: str = ""


@dataclass(frozen=True, slots=True)
class AreaSpec:
    name: str
    fields: tuple[SettingField, ...]


# 模型卡片 provider 选项："" = 未显式配置（跟随环境变量 NNNU_MODEL 或内置默认）、
# 注册表全部内置 provider + 自定义端点（§7.19）
PROVIDER_CHOICES: tuple[str, ...] = ("", *[spec.id for spec in build_registry()], "custom")


SPECS: dict[str, AreaSpec] = {
    # §7.2 工具开关：可开关工具默认挂载，tools_disabled 用来关掉；tools_enabled
    # 是强制启用（等价 --tool），给"上下文没命中也要用"的场合；
    # exec 默认在禁用列表（§11.2 需用户显式开启）；
    # sandbox_network 是沙箱联网总开关（§11.2 网络默认关闭、用户可开）
    "chat": AreaSpec(
        "chat",
        (
            SettingField(
                "tools_enabled",
                "string_list",
                [],
                "settings.chat.toolsEnabled",
                description_key="settings.chat.toolsEnabledDesc",
            ),
            SettingField(
                "tools_disabled",
                "string_list",
                ["exec"],
                "settings.chat.toolsDisabled",
                description_key="settings.chat.toolsDisabledDesc",
            ),
            # §11.2「网络默认关闭、用户可开」：沙箱（code_execution/exec）联网总开关
            SettingField(
                "sandbox_network",
                "bool",
                False,
                "settings.chat.sandboxNetwork",
                description_key="settings.chat.sandboxNetworkDesc",
            ),
        ),
    ),
    # 首页起步建议（对齐上游 starters 区）：生成推荐时给模型看多少条最近活动痕迹
    "starters": AreaSpec(
        "starters",
        (
            SettingField(
                "trace_count",
                "int",
                20,
                "settings.starters.traceCount",
                description_key="settings.starters.traceCountDesc",
                min_value=3,
                max_value=100,
            ),
        ),
    ),
    "appearance": AreaSpec(
        "appearance",
        (
            SettingField(
                "theme",
                "choice",
                "light",
                "settings.appearance.theme",
                choices=("light", "beige", "dark", "glass"),
            ),
            SettingField(
                "ui_language",
                "choice",
                "zh",
                "settings.appearance.uiLanguage",
                choices=("zh", "en"),
            ),
            SettingField(
                "output_language",
                "choice",
                "zh",
                "settings.appearance.outputLanguage",
                choices=("zh", "en"),
            ),
        ),
    ),
    "network": AreaSpec(
        "network",
        (
            SettingField(
                "backend_port", "int", 8001, "settings.network.backendPort", effect="restart"
            ),
            SettingField(
                "frontend_port", "int", 3782, "settings.network.frontendPort", effect="restart"
            ),
            SettingField(
                "cors_origins",
                "string_list",
                ["http://localhost:3782", "http://127.0.0.1:3782"],
                "settings.network.corsOrigins",
                effect="restart",
            ),
        ),
    ),
    "system": AreaSpec(
        "system",
        (
            SettingField(
                "log_level",
                "choice",
                "info",
                "settings.system.logLevel",
                effect="restart",
                choices=("debug", "info", "warning", "error"),
            ),
        ),
    ),
    # §7.19 模型卡片：LLM 接入（embedding/search/TTS 等随 P3/P4 追加同区字段）
    "models": AreaSpec(
        "models",
        (
            SettingField(
                "provider",
                "choice",
                "",
                "settings.models.provider",
                choices=PROVIDER_CHOICES,
                description_key="settings.models.providerDesc",
            ),
            SettingField(
                "base_url",
                "string",
                "",
                "settings.models.baseUrl",
                description_key="settings.models.baseUrlDesc",
            ),
            SettingField(
                "model",
                "string",
                "",
                "settings.models.model",
                description_key="settings.models.modelDesc",
            ),
            SettingField(
                "api_key",
                "secret",
                None,
                "settings.models.apiKey",
                description_key="settings.models.apiKeyDesc",
            ),
            SettingField(
                "temperature",
                "float",
                1.0,
                "settings.models.temperature",
                min_value=0.0,
                max_value=2.0,
            ),
            SettingField(
                "reasoning_effort",
                "choice",
                "",
                "settings.models.reasoningEffort",
                choices=("", "low", "medium", "high"),
            ),
            SettingField(
                "search_provider",
                "choice",
                "",
                "settings.models.searchProvider",
                choices=("", "bing_cn", "duckduckgo", "searxng", "bocha", "serpapi_compat"),
                description_key="settings.models.searchProviderDesc",
            ),
            SettingField(
                "search_base_url",
                "string",
                "",
                "settings.models.searchBaseUrl",
                description_key="settings.models.searchBaseUrlDesc",
            ),
            SettingField(
                "search_api_key",
                "secret",
                None,
                "settings.models.searchApiKey",
                secret_domain="search",
                secret_slot_of="search_provider",
            ),
            SettingField(
                "image_model",
                "string",
                "",
                "settings.models.imageModel",
                description_key="settings.models.imageModelDesc",
            ),
            # §7.9 嵌入：默认本地小模型（bge-small-zh-v1.5，首次使用下载），
            # 想调远程 OpenAI 兼容端点就选 remote 并填 base_url
            SettingField(
                "embedding_provider",
                "choice",
                "",
                "settings.models.embeddingProvider",
                choices=("", "remote"),
                description_key="settings.models.embeddingProviderDesc",
            ),
            SettingField(
                "embedding_base_url",
                "string",
                "",
                "settings.models.embeddingBaseUrl",
                description_key="settings.models.embeddingBaseUrlDesc",
            ),
            SettingField(
                "embedding_model",
                "string",
                "",
                "settings.models.embeddingModel",
                description_key="settings.models.embeddingModelDesc",
            ),
            SettingField(
                "embedding_api_key",
                "secret",
                None,
                "settings.models.embeddingApiKey",
                description_key="settings.models.embeddingApiKeyDesc",
                secret_domain="embedding",
                secret_slot_of="embedding_provider",
            ),
        ),
    ),
    # §7.9 知识库：切块与嵌入的体量参数（改完要重建索引才生效）+ 解析引擎
    "kb": AreaSpec(
        "kb",
        (
            SettingField(
                "chunk_size",
                "int",
                512,
                "settings.kb.chunkSize",
                effect="reindex",
                description_key="settings.kb.chunkSizeDesc",
                min_value=64,
                max_value=2048,
            ),
            SettingField(
                "chunk_overlap",
                "int",
                50,
                "settings.kb.chunkOverlap",
                effect="reindex",
                description_key="settings.kb.chunkOverlapDesc",
                min_value=0,
                max_value=512,
            ),
            SettingField(
                "embedding_batch_size",
                "int",
                32,
                "settings.kb.embeddingBatchSize",
                effect="reindex",
                description_key="settings.kb.embeddingBatchSizeDesc",
                min_value=1,
                max_value=256,
            ),
            SettingField(
                "parse_engine",
                "choice",
                "",
                "settings.kb.parseEngine",
                effect="reindex",
                choices=("", "pymupdf", "markitdown"),
                description_key="settings.kb.parseEngineDesc",
            ),
            # P14 GitHub 源：私有仓库才需要；固定槽位 default（secret_slot_of 指向
            # 一个不存在的字段，_secret_slot 会回落到 "default"）
            SettingField(
                "github_token",
                "secret",
                None,
                "settings.kb.githubToken",
                description_key="settings.kb.githubTokenDesc",
                secret_domain="github",
                secret_slot_of="github_token_slot",
            ),
            # §7.9 P14 腾讯 IMA：知识库 ID 是普通配置；client ID / API key 进
            # user-secrets 的 ima 域，用固定槽位区分两把钥匙
            SettingField(
                "ima_knowledge_base_id",
                "string",
                "",
                "settings.kb.imaKnowledgeBaseId",
                description_key="settings.kb.imaKnowledgeBaseIdDesc",
            ),
            SettingField(
                "ima_client_id",
                "secret",
                None,
                "settings.kb.imaClientId",
                description_key="settings.kb.imaClientIdDesc",
                secret_domain="ima",
                secret_slot="client_id",
            ),
            SettingField(
                "ima_api_key",
                "secret",
                None,
                "settings.kb.imaApiKey",
                description_key="settings.kb.imaApiKeyDesc",
                secret_domain="ima",
                secret_slot="api_key",
            ),
        ),
    ),
    # §7.10 三层记忆：阈值自动整合 + 每模式 LLM 预算（0=关）+ chunk 体量 + 采集开关
    "memory": AreaSpec(
        "memory",
        (
            SettingField(
                "auto_enabled",
                "bool",
                True,
                "settings.memory.autoEnabled",
                description_key="settings.memory.autoEnabledDesc",
            ),
            SettingField(
                "auto_threshold_turns",
                "int",
                20,
                "settings.memory.autoThresholdTurns",
                description_key="settings.memory.autoThresholdTurnsDesc",
                min_value=1,
                max_value=500,
            ),
            SettingField(
                "inject_enabled",
                "bool",
                True,
                "settings.memory.injectEnabled",
                description_key="settings.memory.injectEnabledDesc",
            ),
            SettingField(
                "budget_update",
                "int",
                3,
                "settings.memory.budgetUpdate",
                description_key="settings.memory.budgetUpdateDesc",
                min_value=0,
                max_value=20,
            ),
            SettingField(
                "budget_audit",
                "int",
                2,
                "settings.memory.budgetAudit",
                description_key="settings.memory.budgetAuditDesc",
                min_value=0,
                max_value=20,
            ),
            SettingField(
                "budget_dedup",
                "int",
                2,
                "settings.memory.budgetDedup",
                description_key="settings.memory.budgetDedupDesc",
                min_value=0,
                max_value=20,
            ),
            SettingField(
                "budget_extract",
                "int",
                2,
                "settings.memory.budgetExtract",
                description_key="settings.memory.budgetExtractDesc",
                min_value=0,
                max_value=20,
            ),
            SettingField(
                "update_chunk_chars",
                "int",
                3000,
                "settings.memory.updateChunkChars",
                description_key="settings.memory.updateChunkCharsDesc",
                min_value=500,
                max_value=8000,
            ),
            SettingField(
                "trace_enabled",
                "bool",
                True,
                "settings.memory.traceEnabled",
                description_key="settings.memory.traceEnabledDesc",
            ),
        ),
    ),
    # §7.16 技能市场：可配置远程目录 URL（空 = 只用内置目录）。表单嵌在技能页的
    # 市场标签里，不进设置页卡片清单（P11 登记）——它不是通用设置，改完只影响市场。
    "skills": AreaSpec(
        "skills",
        (
            SettingField(
                "hub_url",
                "string",
                "",
                "settings.skills.hubUrl",
                description_key="settings.skills.hubUrlDesc",
            ),
        ),
    ),
}
