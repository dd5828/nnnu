// 与后端协议对齐的 TS 类型（§7.21 手工镜像，注释指向后端模型）。

import type { CitationSource } from "./stream";

/** 对应 nnnu/api/routers/health.py 的 /api/v1/health 响应。 */
export interface HealthMemory {
  rss_mb: number;
  percent: number;
  available_mb: number;
}

export interface HealthResponse {
  status: string;
  version: string;
  python: string;
  platform: string;
  memory: HealthMemory | null;
  uptime_s: number;
}

/** 对应 nnnu/services/settings/spec.py 的 SettingField 元数据。 */
export interface SettingsFieldMeta {
  key: string;
  type: string;
  label_key: string;
  description_key: string | null;
  effect: "instant" | "restart" | "reindex";
  choices: string[] | null;
  current: unknown;
}

/** 对应 nnnu/api/routers/settings.py 的 GET /api/v1/settings/{area} 响应。 */
export interface SettingsAreaResponse {
  area: string;
  values: Record<string, unknown>;
  fields: SettingsFieldMeta[];
}

/** 对应 nnnu/api/routers/settings.py 的 GET /api/v1/settings/llm-options 响应（§6.10）。
 *  只给 id 与布尔，密钥永不出现在这里。 */
export interface LlmOption {
  value: string;
  provider: string;
  provider_label: string;
  model: string;
  label: string;
  context_window: number | null;
  is_local: boolean;
  missing_key: boolean;
  is_active_default: boolean;
}

export interface LlmOptionsResponse {
  active: string | null;
  active_source: "settings" | "env" | "default" | "unresolved";
  options: LlmOption[];
}

/** 对应 nnnu/core/tool_protocol.py 的 ToolDefinition（§6.3）。 */
export interface ToolDefinitionMeta {
  name: string;
  description: string; // 提示词 i18n 键（后端 prompts/*/chat.yaml）
  parameters: Record<string, unknown>;
  mount: "user_toggleable" | "context_gated" | "always";
  cost_hint: string | null;
}

/** 对应 nnnu/api/routers/plugins.py 的 GET /api/v1/plugins 响应（§6.11 内省）。 */
export interface PluginsResponse {
  tools: { definition: ToolDefinitionMeta; available: boolean }[];
  capabilities: CapabilityMeta[];
}

// ---- 知识库（§7.9 / §8.3，对应 nnnu/services/knowledge/types.py） ----

/** KB 状态机：creating → indexing → ready | error。 */
export type KbStatus = "creating" | "indexing" | "ready" | "error";

/** 文档状态机：parsing → chunking → embedding → done | error；deleted 是终态。 */
export type KbDocStatus = "parsing" | "chunking" | "embedding" | "done" | "error" | "deleted";

export interface KbVersion {
  version: number;
  doc_count: number;
  chunk_count: number;
  dim: number;
  embedding_signature: string;
  created_at: number;
}

export interface KbDoc {
  doc_id: string;
  filename: string;
  stored_name: string;
  mime: string;
  size: number;
  fingerprint: string;
  status: KbDocStatus;
  page_count: number;
  chunk_count: number;
  error: string | null;
  progress: number; // 0~1，当前阶段进度
  note: string; // 给人看的一句（"正在下载嵌入模型 42/95 MB"）
  created_at: number;
  updated_at: number;
}

export interface KbBuild {
  version: number;
  doc_ids: string[];
  previous: Record<string, string>;
  stage: string;
  progress: number;
  note: string;
  cancel_requested: boolean;
  started_at: number;
}

export interface KbManifest {
  id: string;
  name: string;
  engine: string;
  status: KbStatus;
  active_version: number; // 0 = 还没有可用版本
  versions: KbVersion[];
  docs: KbDoc[];
  build: KbBuild | null;
  error: string | null;
  created_at: number;
  updated_at: number;
}

/** 对应 nnnu/services/rag/base.py 的 Hit（score 仅同一次检索内可比）。 */
export interface KbHit {
  doc_id: string;
  kb_id: string;
  score: number;
  text: string;
  page: number | null;
  metadata: Record<string, unknown>;
}

export interface KbSearchResponse {
  mode: string;
  query: string;
  hits: KbHit[];
}

/** 对应 GET /kbs/{id}/docs/{doc_id}/content（文本类阅读器）。 */
export interface KbDocContent {
  doc_id: string;
  filename: string;
  kind: string;
  page_count: number;
  text: string;
}

// ---- 检索引擎（§7.9 P14，对应 services/rag/registry.py） ----

/** `available=false` 时 reason 里有一句给用户看的安装/配置说明。 */
export interface KbEngineInfo {
  id: string;
  available: boolean;
  reason: string;
  needs_embeddings: boolean;
  modes: string[];
}

// ---- GitHub 源同步（§7.9 P14，对应 services/github_source/types.py） ----

export interface GithubSourceDoc {
  path: string;
  sha: string;
  doc_id: string;
}

export interface GithubSource {
  source_id: string;
  repo: string;
  branch: string;
  glob: string;
  auto_sync: boolean;
  interval_minutes: number;
  last_check_at: number;
  last_sync_at: number;
  last_error: string;
  docs: Record<string, GithubSourceDoc>;
}

export interface SourceSyncReport {
  source_id: string;
  added: string[];
  modified: string[];
  deleted: string[];
  unchanged: number;
  skipped: string[];
  failed: { path: string; error: string }[];
  docs_created: number;
  docs_updated: number;
  docs_deleted: number;
}

// ---- 外部库（§7.9 P14，对应 api/routers/external_libs.py） ----

export interface ObsidianVault {
  vault_id: string;
  name: string;
  path: string;
  added_at: number;
}

export interface ObsidianNoteSummary {
  path: string;
  title: string;
  size: number;
  modified_at: number;
}

export interface ObsidianNote {
  vault: ObsidianVault;
  path: string;
  title: string;
  content: string;
  size: number;
  modified_at: number;
}

export interface ObsidianSearchHit {
  path: string;
  snippet: string;
}

export interface ImaStatus {
  configured: boolean;
  knowledge_base_id: string;
  error: string;
}

export interface ImaDocument {
  media_id: string;
  title: string;
  parent_folder_id: string;
  highlight: string;
}

export interface ImaFolder {
  folder_id: string;
  name: string;
  file_number: number;
  folder_number: number;
}

export interface ImaPage {
  documents: ImaDocument[];
  folders: ImaFolder[];
  path: string[];
  next_cursor: string;
  is_end: boolean;
}

export interface ImaItem {
  media_id: string;
  title: string;
  kind: "note" | "file" | "unknown";
  text: string;
  truncated: boolean;
  note?: string;
}

export interface ImaNote {
  note_id: string;
  title: string;
  summary: string;
  folder_name: string;
  created_at: number;
  updated_at: number;
}

export interface MarginNoteDevice {
  device_id: string;
  device_name: string;
  device_kind: string;
  paired_at: string;
  last_seen: string;
  active: boolean;
}

export interface MarginNoteObject {
  object_id: string;
  object_type: string;
  title: string;
  content: string;
  excerpt: string;
  document_id: string | null;
  document_title: string | null;
  page: number | null;
  tags: string[];
  links: string[];
  created_at: string | null;
  updated_at: string | null;
  synced_at?: string;
  device_id?: string;
}

export interface MarginNoteStatus {
  devices: number;
  active_devices: number;
  objects: number;
  last_seen: string;
  cursors: Record<string, string>;
}

export interface LibrariesOverview {
  obsidian: { vaults: ObsidianVault[] };
  ima: ImaStatus;
  marginnote: MarginNoteStatus;
}

// ---- 笔记本（§8.2 / §9.1，对应 nnnu/services/notebooks/models.py） ----

/** 记录类型：批一三种 + 批二补的 question（出题回合存进笔记本的记录）+ P6 的 research
 *  + P7 的 visualize / math_animator + P9 的 co_writer（协作写作的文档存到笔记本）。
 *  solve / question 是历史类型（解题、出题能力已下线），保留只为读旧记录。
 *  与后端 `services/notebooks/models.py:RecordType` 同一张表（多了就两边一起加）。 */
export type NotebookRecordType =
  | "chat"
  | "solve"
  | "note"
  | "question"
  | "research"
  | "visualize"
  | "math_animator"
  | "co_writer";

export interface NotebookRecord {
  id: string;
  notebook_id: string;
  type: NotebookRecordType;
  title: string;
  content_md: string;
  source_ref: string | null; // 来源会话 id（聊天里存进来的那条）
  created_at: number;
}

/** 列表端点每条带 record_count；详情端点带 records。 */
export interface Notebook {
  id: string;
  name: string;
  description: string | null;
  created_at: number;
  record_count?: number;
  records?: NotebookRecord[];
}

/** GET /api/v1/notebooks/records/{id}（P9 引用深链跟随）：记录 + 当前归属的笔记本名。 */
export interface RecordDetail extends NotebookRecord {
  notebook_name: string;
}

/** 对应 GET /api/v1/plugins（§6.11）：能力清单里的 stages 是声明式的阶段顺序。 */
export interface CapabilityStageMeta {
  key: string;
  label_i18n: string;
  max_rounds: number;
  max_tokens: number;
}

export interface CapabilityMeta {
  name: string;
  version: string;
  stages: CapabilityStageMeta[];
  config_schema: Record<string, unknown>;
  default_model_role: string;
}

// ---- 题库（§7.4 / §8.2，对应 nnnu/services/question_bank/models.py） ----

export type QuestionType = "single" | "multi" | "short";

/** 题库筛选：全部 / 错题（wrong_count > 0）/ 未作答（还没作答过）。 */
export type QuestionFilter = "all" | "wrong" | "unanswered";

/** LLM 分类出的错因（固定枚举键；展示文案 questions.cause_*）。 */
export type ErrorCause =
  | "concept_unclear"
  | "misread"
  | "calculation"
  | "method_missing"
  | "memory_weak";

export interface Question {
  id: string;
  stem: string;
  options: string[]; // 裸文本，选项标签 A/B/C/D 按位置推
  answer: string; // 客观题是标签（多选升序拼接如 "AC"）；简答是参考答案
  explanation: string | null;
  source: string | null; // manual | tool | mastery | variant（旧数据还有 deep_question）
  tags: string[];
  note: string; // 用户笔记（Markdown；与 explanation 是两回事）
  note_updated_at: number | null;
  error_causes: ErrorCause[]; // LLM 分类的错因，可手改
  parent_id: string | null; // 变式题的出处题（软引用）
  mastery: number; // 0–1，界面按百分比显示
  wrong_count: number;
  last_attempt_at: number | null;
  created_at: number;
  type: QuestionType;
  knowledge_point: string;
  difficulty: string; // easy | medium | hard
  session_id: string | null;
  node_id: string | null; // 挂在学习路径的哪个节点上（软引用，节点删了就置空）
}

export interface QuestionAttempt {
  id: string;
  question_id: string;
  session_id: string | null;
  answer: string;
  correct: boolean;
  score: number;
  feedback: string | null;
  source: string; // deterministic | llm
  created_at: number;
}

/** 对应 GET /api/v1/questions：列表 + 三个筛选各自的条数（徽标用）。 */
export interface QuestionListResponse {
  questions: Question[];
  counts: { all: number; wrong: number; unanswered: number };
}

/** 对应 POST /api/v1/questions/{id}/attempt（本批新增的判分端点）。 */
export interface AttemptResponse {
  attempt: QuestionAttempt;
  question: Question;
  grading: {
    correct: boolean;
    score: number;
    feedback: string;
    source: string; // deterministic | llm
  };
}

// ---- 题库增强（P9：笔记 / AI 分类 / 举一反三） ----

/** 对应 GET /api/v1/questions/{id}/similar：题库内的相似题（零 LLM 排序）。 */
export interface SimilarItem {
  question: Question;
  score: number; // Jaccard 相似度 0–1（提示用，不是判重）
}

export interface SimilarResponse {
  question_id: string;
  low_confidence: boolean; // 题面太短：分数仅供参考
  items: SimilarItem[];
}

/** 对应 POST /api/v1/questions/{id}/classify：分类建议（题目本体已写回 question）。 */
export interface ClassifySuggestion {
  knowledge_point: string;
  tags: string[];
  error_causes: ErrorCause[];
  reason: string;
}

export interface ClassifyResponse {
  question: Question;
  suggestion: ClassifySuggestion;
}

/** 变式题草稿（预览态，无 id；采纳走 POST /questions/batch 才入库）。 */
export interface VariantDraft {
  stem: string;
  options: string[];
  answer: string;
  explanation: string;
  type: QuestionType;
  difficulty: string;
  knowledge_point: string;
  tags: string[];
  duplicate_score: number; // 与库内最像的题的相似度（同模板换数字天然很高，只作提示）
}

/** 知识库素材脚注（origin=kb 时有）。 */
export interface VariantSource {
  kb_id: string;
  doc_id: string;
  kb_name: string;
  filename: string;
  page: number | null;
  score: number;
  snippet: string;
}

export interface VariantsResponse {
  question_id: string;
  origin: "kb" | "ai"; // 实际用了哪条路
  degraded: boolean; // 想用知识库但没素材，降级为纯 AI
  sources: VariantSource[];
  variants: VariantDraft[];
}

/** 对应 POST /api/v1/questions/batch：批量入库（预览采纳入口）。 */
export interface BatchAdoptResponse {
  questions: Question[];
}

// ---- 学习路径（§7.5 / §8.2，对应 nnnu/services/learning/models.py） ----

/** 节点类型（批三重做后四类）：前两类定量过门（90 分），后两类定性过门（自己讲一遍）。 */
export type NodeType = "memory" | "procedure" | "concept" | "design";

/** 节点的门怎么算：quantitative 看分数、qualitative 看评定。 */
export type GateKind = "quantitative" | "qualitative";

/** 节点四态（§7.5：未开始 / 学习中 / 已过门 / 待复习）。 */
export type NodeState = "not_started" | "learning" | "mastered" | "reviewing";

/** 下一目标要做什么（服务端每回合现算；`complete` = 全部过门）。 */
export type NextAction = "answer_pending" | "review" | "probe" | "practice" | "assess" | "complete";

/** 路径模式：learn 学新知识（先讲后测）；consolidate 学习巩固（以测代讲）。 */
export type PathMode = "learn" | "consolidate";

export interface LearningPath {
  id: string;
  topic: string;
  title: string;
  summary: string | null;
  mode: PathMode;
  // **没有 current_node_id**：门就是游标，下一步由服务端按「哪些节点已过门」现算
  session_id: string | null;
  created_at: number;
  updated_at: number;
}

export interface LearningNode {
  id: string;
  path_id: string;
  parent_id: string | null;
  title: string;
  node_type: NodeType;
  description: string;
  depth: number; // 树深（根 0），前端按它缩进
  sort_order: number;
  mastery: number; // 节点级 0–100（题级是 Question.mastery 的 0–1，两个别混）
  state: NodeState;
  review_stage: number; // 复习阶梯档位（下标）
  next_review_at: number | null;
  last_practiced_at: number | null;
  assess_passed: boolean; // 定性节点最近一次评定的结论
  assessed_at: number | null;
  // 下面四个是服务端算出来的（computed_field），前端**只读不镜像**
  gate: number | null; // 定量门（分数线）；定性节点为 null
  gate_kind: GateKind;
  cleared: boolean; // 是否已过门
  due: boolean; // 已过门且复习到期
  created_at: number;
  updated_at: number;
}

/** 看板汇总：`mastered`/`progress` 一律数「已过门」；`due` 与它正交（可重叠）。 */
export interface PathStats {
  total: number;
  mastered: number; // 已过门（含到期待复习的）
  learning: number; // 碰过但没过门
  not_started: number;
  due: number; // 已过门且到期
  progress: number; // 0–1 = 已过门 / total
  weak: number;
}

export interface WeakPoint {
  node_id: string;
  title: string;
  node_type: NodeType;
  mastery: number;
  gate: number; // 定量门；定性记 0（看板按定性样式渲染）
  gate_kind: GateKind;
  gap: number; // 距过门还差多少
  attempted: number;
  wrong: number;
}

export interface ReviewItem {
  node_id: string;
  title: string;
  node_type: NodeType;
  mastery: number;
  gate: number | null;
  gate_kind: GateKind;
  state: NodeState;
  review_stage: number;
  next_review_at: number | null;
  overdue: boolean;
}

/** 服务端现算的下一目标（状态块 / 工具输出 / 看板是同一个对象）。 */
export interface NextTarget {
  action: NextAction;
  node_id: string | null;
  node_title: string | null;
  node_type: NodeType | null;
  gate: number | null;
  gate_kind: GateKind | null;
  mastery: number;
  reason: string; // 人话一句，直接展示
  due_at: number | null;
}

/** 路径卡片：路径本体 + 汇总 + 「接着学什么」（列表端点）。 */
export interface LearningPathCard extends LearningPath {
  stats: PathStats;
  next_review_at: number | null;
  next_title: string | null;
  next_action: NextAction | null;
}

export interface LearningPathListResponse {
  paths: LearningPathCard[];
}

/** 路径详情：树 + 汇总 + 薄弱点 + 复习建议 + 下一目标（看板全部数据在一个响应里）。 */
export interface LearningPathDetail {
  path: LearningPath;
  nodes: LearningNode[];
  stats: PathStats;
  weak_points: WeakPoint[];
  reviews: ReviewItem[];
  next_target: NextTarget;
}

/** 对应 POST /learning/paths/{id}/session：只把这条路径的会话备好（绑定 + 改标题）。
 *  没有 turn_id——端点不跑回合，第一句由用户在输入框里打（对齐上游 launch-intent）。 */
export interface LearningSessionResponse {
  path_id: string;
  session_id: string;
}

/** 对应 POST /learning/paths/{id}/leave（对齐 `mastery_leave`）：只解开会话绑定，
 *  进度/题目/作答全留；会话本体还在（想接回去走 `mastery_switch`）。 */
export interface LearningLeaveResponse {
  left: string;
}

/** 跳过此题 / 重做路径的响应：路径详情 + 这一步动了多少（skipped 张卡 / reset 个节点）。 */
export interface LearningPathActionResponse extends LearningPathDetail {
  skipped?: number;
  reset?: number;
}

/** 跨路径的到期复习（`GET /learning/reviews`）：ReviewItem 加它属于哪条路径。 */
export interface DueReview extends ReviewItem {
  path_id: string;
  path_title: string;
}

export interface DueReviewListResponse {
  reviews: DueReview[];
}

/** 一次调研（`GET /research/runs`）：库里的那一行原样 + 会话标题（JOIN 来的）。
 *  报告正文不在列表里——它是要现查的，只在详情端点给（见 ResearchRunDetail.report）。 */
export type ResearchRunStatus = "confirming" | "researching" | "reported" | "partial" | "abandoned";
export type ResearchDepthValue = "quick" | "standard" | "deep";

export interface ResearchSubtopic {
  title: string;
  overview: string;
}

export interface ResearchRun {
  id: string;
  session_id: string;
  topic: string;
  refined_topic: string;
  mode: string;
  depth: string;
  subtopics: ResearchSubtopic[];
  status: ResearchRunStatus;
  failed_subtopics: string[];
  answer_message_id: string | null;
  created_at: number;
  updated_at: number;
  session_title: string;
}

export interface ResearchRunListResponse {
  runs: ResearchRun[];
  total: number;
}

/** 成稿那条助手消息：正文（`[n]` 已重排好）+ 来源（跟聊天页同一套 CitationSource 形状）。 */
export interface ResearchRunReport {
  message_id: string;
  content_md: string;
  citations: CitationSource[];
  created_at: number;
}

export interface ResearchRunDetail extends ResearchRun {
  report: ResearchRunReport | null;
}

// ---- 记忆（§7.10，手工镜像 nnnu/api/routers/memory.py + services/memory）----

export type MemoryLayer = "l1" | "l2" | "l3";

/** 条目来源（写者身份）：consolidator / model（write_memory 工具）/ human（工作台）。 */
export type MemoryOrigin = "consolidator" | "model" | "human";

/** L2/L3 文档里的一条 bullet（store.parse_entry + graph.entry_view 的展示视图）。 */
export interface MemoryEntryView {
  id: string | null; // mem-xxxxxxxx；null = 手写未纳管（audit 补 id 前只读展示）
  date: string; // YYYY-MM-DD
  text: string;
  refs: string[]; // ["L1:chat/2026-09.jsonl#123"] / ["L2:chat#mem-…"]
  stale: boolean; // audit 判引用失效后标注
  origin: MemoryOrigin | string;
  edited: boolean; // 人工编辑保护开关（state.json 权威）
  layer: "l2" | "l3";
  key: string;
  line: number; // 文件内 1-based 行号（仅供展示）
}

export interface MemoryDocStats {
  entries: number;
  stale: number;
  edited: number;
  anonymous: number; // 手写未纳管条数
}

/** 一份 L2/L3 文档：渲染文本 + 条目 + 计数。 */
export interface MemoryDocView {
  layer: "l2" | "l3";
  key: string;
  text: string;
  entries: MemoryEntryView[];
  stats: MemoryDocStats;
}

export interface MemoryL1Stats {
  files: string[]; // 月度文件（旧→新）
  lines: number;
  bytes: number;
  events: Record<string, number>; // 事件种类 → 行数
}

export interface MemoryConfigView {
  auto_enabled: boolean;
  auto_threshold_turns: number;
  inject_enabled: boolean;
  budget_update: number;
  budget_audit: number;
  budget_dedup: number;
  budget_extract: number;
  update_chunk_chars: number;
  trace_enabled: boolean;
}

/** 一次整合运行（state.json 的 last_run；202 回的 run 同形）。 */
export interface ConsolidationRun {
  id: string; // mrun-…
  trigger: "manual" | "auto" | string;
  status: "queued" | "running" | "ok" | "error" | "interrupted" | string;
  started_at: number;
  finished_at: number | null;
  stats: Record<string, number>;
  events: string[];
  error: string | null;
}

/** GET /api/v1/memory：三层概览（计数、水位、待整合回合、上次运行、是否在跑）。 */
export interface MemoryOverview {
  trace_enabled: boolean;
  surfaces: string[];
  l3_docs: string[];
  l1: Record<string, MemoryL1Stats>;
  l2: Record<string, MemoryDocStats>;
  l3: Record<string, MemoryDocStats>;
  watermarks: Record<string, { file: string; line: number }>;
  turns_since_consolidation: number;
  config: MemoryConfigView;
  last_run: ConsolidationRun | null;
  consolidating: boolean;
}

/** L1 轨迹一行（trace.py 的五键：ts/surface/session_id/event/data）。 */
export interface MemoryL1Row {
  ts: number;
  surface: string;
  session_id: string | null;
  event: string; // user_message | tool_call | assistant_done | ask_user | cost
  data: Record<string, unknown>;
}

export interface MemoryL1Page {
  surface: string;
  file: string;
  files: string[];
  total: number;
  offset: number;
  limit: number;
  rows: MemoryL1Row[];
}

export interface MemoryDocsResponse {
  layer: "l2" | "l3";
  docs: MemoryDocView[];
}

/** 图谱节点：L2/L3 条目或 L1 行；broken = 引用目标已失效（不静默消失）。 */
export interface MemoryGraphNode {
  id: string;
  layer: MemoryLayer;
  key: string;
  kind: string; // 条目节点恒为 "entry"；L1 节点是事件种类；断链是 "broken"
  text: string;
  date: string;
  ref: string;
  stale: boolean;
  edited: boolean;
  origin: MemoryOrigin | string;
  broken: boolean;
}

export interface MemoryGraphEdge {
  source: string;
  target: string;
}

export interface MemoryGraphPayload {
  root: string | null; // null = 全景
  depth: number;
  nodes: MemoryGraphNode[];
  edges: MemoryGraphEdge[];
}

/** 语义知识图谱实体（consolidator extract 模式产出；id 即实体名，同名已归并）。 */
export interface SemanticGraphNode {
  id: string;
  name: string;
  type: string; // person / topic / project / preference / other（未知一律 other）
  refs: string[]; // 证据条目 id（mem-…）；无有效引用的不落盘
  count: number; // 引用条数
  samples: string[]; // 前两条证据正文（截断）
}

/** 语义知识图谱关系：实体名之间的有向边。 */
export interface SemanticGraphEdge {
  source: string; // 实体 name
  target: string; // 实体 name
  type: string; // 关系短语（≤12 字）
  refs: string[];
  count: number;
}

export interface SemanticGraphStats {
  entities?: number;
  relations?: number;
  dropped_entities?: number;
  dropped_relations?: number;
  llm_calls?: number;
}

/** GET /api/v1/memory/graph?mode=semantic：派生工件视图（无工件 = 空态）。 */
export interface SemanticGraphPayload {
  mode: "semantic";
  updated_at: number;
  stale: boolean; // 源条目改过但还没重抽（实时比对，不落盘）
  nodes: SemanticGraphNode[];
  edges: SemanticGraphEdge[];
  stats: SemanticGraphStats;
}

export interface ConsolidateResponse {
  started: boolean;
  run: ConsolidationRun;
}

// ---- Co-Writer 协作编辑器（§7.13，对应 nnnu/api/routers/co_writer.py） ----

/** 六个改写动作（键与后端 co_writer/models.ACTIONS 同一张表）。 */
export type CoWriterAction = "rewrite" | "expand" | "shorten" | "translate" | "tone" | "free";

/** 文档元数据（正文不在表里：单独存文件，见后端 co_writer/storage.py）。 */
export interface CoWriterDoc {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
}

/** 列表端点每条带正文预览（服务端只读文件头算出来的）。 */
export interface CoWriterDocSummary extends CoWriterDoc {
  preview: string;
}

/** 详情端点带整篇正文。 */
export interface CoWriterDocDetail extends CoWriterDoc {
  content: string;
}

/** 行级 diff 的一行（服务端 difflib 产出；纯展示，写回不回放 ops）。 */
export interface CoWriterDiffOp {
  tag: "eq" | "del" | "add";
  text: string;
}

export interface CoWriterDiffStats {
  added: number;
  deleted: number;
  kept: number;
}

/** 工具轨迹一条：结果（摘要/成败/detail）× 调用参数按 call_id 合并。 */
export interface CoWriterTraceEntry {
  tool_name: string;
  call_id: string;
  ok: boolean;
  summary: string;
  detail?: Record<string, unknown>;
  args: Record<string, unknown>;
}

/** 成本记账（CostTracker.summary() 的镜像；界面只用 tokens/cost）。 */
export interface CoWriterUsage {
  tokens: number;
  cost: number;
  per_model: Record<
    string,
    {
      provider: string;
      model: string;
      input_tokens: number;
      output_tokens: number;
      calls: number;
      cost: number;
    }
  >;
}

/** 一次改写的完整结果（发起端点响应；编辑还在待确认状态，确认前文档不变）。 */
export interface CoWriterEditResult {
  edit_id: string;
  original: string;
  edited: string;
  ops: CoWriterDiffOp[];
  stats: CoWriterDiffStats;
  trace: CoWriterTraceEntry[];
  citations: CitationSource[];
  usage: CoWriterUsage;
  degraded: string | null; // kb_not_ready = 勾了知识库但没就绪，这轮没接地
  model: string;
}

/** 确认响应：doc 是更新后的元数据；正文要前端自己按 start/end 写回（不回传整篇）。 */
export interface CoWriterAcceptResponse {
  doc: CoWriterDoc;
  applied: true;
}

export interface CoWriterRejectResponse {
  rejected: string;
}

export type CoWriterResolveResponse = CoWriterAcceptResponse | CoWriterRejectResponse;

// ---- Book 活书引擎（§7.14，对应 nnnu/api/routers/book.py） ----

/** 五个书状态（键与后端 book/models.BOOK_STATUSES 同一张表）。 */
export type BookStatus = "draft" | "compiling" | "paused" | "ready" | "error";

/** 块状态：待生成 / 生成中 / 成稿 / 失败（失败不炸整书）。 */
export type BlockStatus = "pending" | "compiling" | "done" | "error";

/** 十二类块（键与后端 BLOCK_TYPES、prompts/book.yaml 三处同表）。 */
export type BlockType =
  | "text"
  | "callout"
  | "quiz"
  | "flashcard"
  | "timeline"
  | "code"
  | "figure"
  | "interactive_html"
  | "animation"
  | "concept_graph"
  | "deep_dive"
  | "note";

/** 题库来源的口径（后端 validate_sources 白名单）。 */
export type BookQuestionFilter = "all" | "wrong" | "ids";

/** 建书时的素材选择（形状与后端 validate_sources 一致）。 */
export interface BookSources {
  kbs: string[];
  notebooks: string[];
  sessions: string[];
  questions: { filter: BookQuestionFilter; ids: string[] } | null;
}

export interface BookSourceRef {
  kind: "kb" | "notebook" | "question" | "session";
  ref: string;
  label: string;
}

/** 块计划一条：类型 + 聚焦点（编译按它逐块生成）。 */
export interface BookBlockPlan {
  type: string;
  focus: string;
}

export interface BookChapter {
  key: string;
  title: string;
  summary: string;
  objectives: string[];
  content_type: string;
  blocks_plan: BookBlockPlan[];
  source_refs: BookSourceRef[];
}

export interface BookConceptGraph {
  nodes: { id: string; label: string; group: string }[];
  edges: { source: string; target: string; label: string }[];
}

/** books.spine 列的完整形状（章节树 + 概念图 + 编译参数）。 */
export interface BookSpine {
  chapters: BookChapter[];
  concept_graph: BookConceptGraph;
  language: string;
  material_chars: number;
}

export interface Book {
  id: string;
  title: string;
  sources: BookSources;
  spine: BookSpine;
  status: BookStatus;
  fingerprints: Record<string, unknown>;
  error: string;
  created_at: number;
  updated_at: number;
}

/** 整书进度读数（后端 progress.py 现算；completion 是 0~1）。 */
export interface BookProgress {
  pages: number;
  visited: number;
  bookmarked: number;
  completed: number;
  completion: number;
  quizzes: { total: number; answered: number; correct: number };
  weak_chapters: {
    chapter_key: string;
    page_id: string;
    answered: number;
    correct: number;
    accuracy: number;
  }[];
}

/** 每章一行的估算（cost 单位随价格表；未知模型 priced=false，只报 token）。 */
export interface BookEstimateChapter {
  key: string;
  title: string;
  blocks: number;
  input_tokens: number;
  output_tokens: number;
  tokens: number;
  cost: number;
  seconds: number;
}

export interface BookEstimate {
  model: string;
  priced: boolean;
  basis: { material_chars: number; chars_per_token: number; prompt_overhead_chars: number };
  chapters: BookEstimateChapter[];
  totals: {
    chapters: number;
    blocks: number;
    input_tokens: number;
    output_tokens: number;
    tokens: number;
    cost: number;
    seconds: number;
  };
}

/** 列表端点每条 = 书 + 章数 + 问题清单 + 进度摘要。 */
export interface BookSummary extends Book {
  chapter_count: number;
  issues: string[];
  progress: BookProgress;
}

/** 页的看板口径摘要（GET 详情用；payload 走页详情端点）。 */
export interface BookPageMeta {
  id: string;
  chapter_key: string;
  page_no: number;
  visited: boolean;
  bookmarked: boolean;
  block_count: number;
  blocks_done: number;
  blocks_error: number;
  blocks: { id: string; type: string; status: BlockStatus }[];
}

/** 源漂移报告：added=快照后新增、changed=内容变了、missing=没了。 */
export interface BookHealth {
  status: "ok" | "drift";
  drift: { change: "added" | "changed" | "missing"; ref: string; label: string }[];
  counts: { added: number; changed: number; missing: number };
}

/** GET /books/{id}：前端轮询的主数据源。 */
export interface BookDetail extends Book {
  issues: string[];
  estimate: BookEstimate;
  pages: BookPageMeta[];
  progress: BookProgress;
  health: BookHealth | null;
}

/** 页内一个类型化块（payload 形状按 type 定，见后端 models.validate_block_payload）。 */
export interface BookBlock {
  id: string;
  type: string;
  status: BlockStatus;
  title: string;
  focus: string;
  payload: Record<string, unknown>;
  source_refs: BookSourceRef[];
  error: string;
  created_at: number;
  updated_at: number;
}

export interface BookPageMessage {
  id: string;
  page_id: string;
  role: "user" | "assistant";
  content_md: string;
  citations: CitationSource[];
  created_at: number;
}

/** 每块最近一次测验作答（页详情带回；刷新/翻页回来还要显示答没答对）。 */
export interface BookAttempt {
  block_id: string;
  answer: string[];
  correct: boolean;
}

/** GET /books/{id}/pages/{pid}（阅读器用）：块含 payload + 页聊天历史 + 最近作答。 */
export interface BookPageDetail {
  id: string;
  book_id: string;
  chapter_key: string;
  page_no: number;
  visited: boolean;
  bookmarked: boolean;
  updated_at: number;
  chapter: BookChapter;
  blocks: BookBlock[];
  messages: BookPageMessage[];
  attempts: BookAttempt[];
}

/** 块编辑六种操作共用的请求体（各 op 用得到的字段见后端校验）。 */
export interface BookBlockEditBody {
  op: "move" | "update" | "delete" | "insert" | "regenerate" | "retype";
  block_id?: string;
  type?: string;
  payload?: Record<string, unknown>;
  focus?: string;
  direction?: "up" | "down";
  after_block_id?: string;
}

/** 块编辑的两种响应：常规回全量块数组；animation 再生 202 回 started。 */
export type BookBlocksResponse = { blocks: BookBlock[] } | { started: true; block_id: string };

export interface BookChatResponse {
  answer: string;
  citations: CitationSource[];
  message_id: string;
  degraded: string | null;
  model: string;
}

export interface BookAttemptResponse {
  correct: boolean;
  explanation: string;
  attempt_id: string;
}

export interface BookCompileResponse {
  started: boolean;
}

export interface BookPauseResponse {
  paused: boolean;
}

// ---- 技能（§7.16，P11）----

/** 技能列表项（磁盘 ∪ skills_meta 的对账视图）；missing = 库里有行但目录没了。 */
export interface SkillSummary {
  name: string;
  description: string;
  when_to_use: string;
  source: string; // local | market
  hub_ref: string | null;
  enabled: boolean;
  installed_at: number | null;
  files_count: number;
  missing: boolean;
  broken: string | null;
}

export interface SkillFileInfo {
  path: string;
  size: number;
}

/** 安全门发现（§11.4）：severity 为 block 时市场安装会被拒绝。 */
export interface GateFinding {
  rule: string;
  severity: "block" | "warn";
  path: string;
  excerpt: string;
}

export interface GateReport {
  ok: boolean;
  findings: GateFinding[];
}

/** 市场安装的来源快照（.provenance.json）；本地技能为 null。 */
export interface SkillProvenance {
  source?: string;
  hub?: string;
  slug?: string;
  version?: string;
  author?: string;
  license?: string;
  homepage?: string;
  installed_at?: number;
}

export interface SkillDetail {
  name: string;
  description: string;
  when_to_use: string;
  source: string;
  hub_ref: string | null;
  enabled: boolean;
  installed_at: number | null;
  missing: boolean;
  broken: string | null;
  content: string;
  files: SkillFileInfo[];
  gate: GateReport | null;
  provenance: SkillProvenance | null;
}

/** 市场条目卡片（README 式摘要；files 只给路径清单）。 */
export interface SkillHubEntry {
  slug: string;
  name: string;
  version: string;
  author: string;
  license: string;
  source: string; // builtin | remote
  homepage: string;
  description: Record<string, string>;
  when_to_use: Record<string, string>;
  files: string[];
  installed?: boolean;
}

export interface SkillHubResponse {
  entries: SkillHubEntry[];
  hub_url: string;
  remote_ok: boolean;
  remote_error: string | null;
}

/** 市场条目详情：多出安装前预扫描报告与真实技能名。 */
export interface SkillHubDetail extends SkillHubEntry {
  skill_name: string;
  gate: GateReport;
  installed?: boolean;
}

// ── MCP（§7.17）──────────────────────────────────────────────────────────
// 明文密钥永远不出后端：回显的只有 secret_fields 里的掩码（set/masked/pending）。

export type McpStatus = "connected" | "connecting" | "error" | "needs_auth" | "disabled";

export interface McpSecretField {
  set: boolean;
  masked: string | null;
  pending: boolean;
}

/** 凭据说明：哪个密钥进哪个头（catalog_entry 装来的服务器由目录预填）。 */
export interface McpCredential {
  kind: "apikey" | "oauth";
  header: string;
  value_template: string;
  secret_names: string[];
}

export interface McpToolRow {
  name: string; // 服务器认的名字
  wrapped: string; // 线上名 mcp_<server>_<tool>（没连上过时为空串）
  description: string;
  enabled: boolean;
}

export interface McpServer {
  id: string;
  name: string;
  transport: string; // stdio | sse | streamable_http
  command: string;
  args: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  credential: McpCredential | null;
  enabled: boolean;
  disabled_tools: string[];
  connect_timeout_s: number;
  tool_timeout_s: number;
  catalog_entry: string;
  secret_fields: Record<string, McpSecretField>;
  oauth: { authorized: boolean; scope: string } | null;
  tools: McpToolRow[];
  status: McpStatus;
  error: string;
}

/** 目录条目里的凭据字段（target=header 进请求头，target=query 进 URL 查询串）。 */
export interface McpCatalogField {
  key: string;
  label: Record<string, string>;
  target: "header" | "query";
  name: string;
  value_template: string;
  placeholder: string;
  required?: boolean;
}

export interface McpCatalogEntry {
  id: string;
  name: string;
  display_name: string;
  description: Record<string, string>;
  transport: string;
  url?: string;
  command?: string;
  args?: string[];
  requires?: Record<string, string>;
  fields: McpCatalogField[];
  homepage?: string;
  self_service?: boolean;
}

/** 测试连接的结果（失败也是一条能读的原因，不是异常）。 */
export interface McpProbeResult {
  ok: boolean;
  status: McpStatus;
  tools: { name: string; wrapped: string; description: string }[];
  error: string;
}

/** 新建/修改的请求体：只传要改的字段；secrets 是仅入参的明文（空串 = 删掉该字段）。 */
export interface McpServerInput {
  id?: string;
  name?: string;
  transport?: string;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  url?: string;
  headers?: Record<string, string>;
  credential?: McpCredential;
  enabled?: boolean;
  disabled_tools?: string[];
  connect_timeout_s?: number;
  tool_timeout_s?: number;
  catalog_entry?: string;
  secrets?: Record<string, string>;
}

// ── CLI 应用（§7.18）────────────────────────────────────────────────────
// 「装没装」由后端按「程序此刻找不找得到」判定（installed/program_path），
// 不是按记录：用户手删了 venv、PATH 换了版本，界面要如实反映。

export interface CliAppParam {
  type?: string;
  description?: string;
  items?: { type?: string };
}

/** 一条目录条目/一件应用的完整视图（list 与 detail 同一形状）。 */
export interface CliApp {
  id: string;
  name: string;
  description: Record<string, string>;
  category: string;
  entry_point: string;
  cmd: string;
  argv_template: string[];
  params_schema: { type?: string; properties?: Record<string, CliAppParam>; required?: string[] };
  guide: Record<string, string>;
  guide_url: string;
  install: {
    kind: "preinstalled" | "pip" | "npm" | "bundled";
    target: string;
    package_manager: string;
  };
  version: string;
  requires: Record<string, string>;
  homepage: string;
  platform: string;
  default_timeout_s: number;
  network: boolean;
  origin: "catalog" | "local";
  source_url: string;
  // 运行时判定
  installed: boolean;
  program_path: string;
  platform_supported: boolean;
  installed_at: number | null;
  install_log?: string;
}

/** 目录来源（署名与收录口径，页脚显示）。 */
export interface CliAppCatalogMeta {
  version?: number;
  note?: string;
  source?: string;
  commit?: string;
  commit_date?: string;
  imported?: number;
  filtered?: string;
}

export interface CliAppsResponse {
  apps: CliApp[];
  total: number;
  installed_count: number;
  catalog: CliAppCatalogMeta;
}

export interface CliAppInstallResult {
  ok: boolean;
  kind: string;
  message: string;
  program: string;
  log_path: string;
  duration_s: number;
}

export interface CliAppInstallResponse {
  app_id: string;
  result: CliAppInstallResult;
  app: CliApp | null;
}

// ---- 子代理（§7.12）：连接配置 + 导入的历史会话 ----

/** 连接清单 + 选项元信息（`GET /api/v1/agents`）。`supported=false` 的 kind 能建能探测，
 *  咨询时后端会如实拒绝——界面上要把「能用」和「先记着」分开显示。 */
export interface AgentKindMeta {
  kind: string;
  default_command: string[];
  supported: boolean;
}

export interface AgentConnection {
  id: string;
  kind: string;
  display_name: string;
  label: string;
  cwd: string;
  model_override: string;
  permission_mode: string;
  command: string[];
  created_at: number;
  /** 实际启动命令（自定义优先，否则 kind 默认） */
  argv: string[];
  supported: boolean;
}

export interface AgentConnectionsResponse {
  connections: AgentConnection[];
  kinds: AgentKindMeta[];
  permission_modes: string[];
  /** 后端是否允许自定义启动命令（`NNNU_AGENTS_ALLOW_CUSTOM_COMMAND`，默认关） */
  custom_command_allowed: boolean;
}

/** 探测结果（真跑了一次 `<程序> --version`，不是看文件在不在）。 */
export interface AgentProbe {
  connection_id: string;
  available: boolean;
  supported: boolean;
  argv: string[];
  detail: string;
}

export interface AgentConnectionResponse {
  connection: AgentConnection;
}

export interface AgentProbeResponse {
  probe: AgentProbe;
}

/** 一条导入的历史会话（元数据；正文另取）。 */
export interface AgentImportSession {
  id: string;
  source: string;
  source_id: string;
  title: string;
  cwd: string;
  started_at: number | null;
  ended_at: number | null;
  message_count: number;
  imported_at: number | null;
  /** 扫描候选里才有：来源文件路径 / 项目目录名 / 是否已导入 / 来源又有新内容 */
  path?: string;
  project?: string;
  imported?: boolean;
  changed?: boolean;
}

export interface AgentImportListResponse {
  sessions: AgentImportSession[];
  total: number;
  limit: number;
  offset: number;
}

export interface AgentImportScanResponse {
  root: string;
  roots: string[];
  sessions: AgentImportSession[];
  skipped: { path: string; reason: string }[];
  truncated: boolean;
  sources: string[];
}

export interface AgentImportMessage {
  role: string;
  text: string;
  ts: number | null;
}

export interface AgentImportDetailResponse {
  session: AgentImportSession;
  messages: AgentImportMessage[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface AgentImportResult {
  root: string;
  imported: AgentImportSession[];
  unchanged: string[];
  errors: { id: string; reason: string }[];
  skipped: { path: string; reason: string }[];
  truncated: boolean;
}

// ---- IM 伴侣（§7.11 P13）：配置、渠道 schema 与 IM 会话 ----

/** 密钥只回掩码摘要；`pending` 保留给「先探测再生效」类字段，渠道这里通常 false。 */
export interface PartnerChannelSecret {
  set: boolean;
  masked: string | null;
  pending: boolean;
}

/** `GET /api/v1/partners` 里的渠道视图（与 spec.ChannelKind + 服务层计算字段对齐）。 */
export interface PartnerChannelView {
  kind: string;
  display_name: string;
  mode: "webhook" | "long_connection" | "qr" | "reverse_ws";
  /** 平台侧要填的回调地址；空串 = 不需要（微信扫码） */
  entrypoint: string;
  enabled: boolean;
  config: Record<string, unknown>;
  secrets: Record<string, PartnerChannelSecret>;
}

/** 伴侣配置 + 人格 + 工作区 + 渠道掩码视图。 */
export interface Partner {
  id: string;
  name: string;
  model: string | null;
  kb_ids: string[];
  /** kb_id → 允许检索的 doc_id 列表；缺省或空 = 整个库 */
  kb_doc_ids: Record<string, string[]>;
  skill_names: string[];
  notebook_ids: string[];
  allowlist: string[];
  allow_first_sender: boolean;
  tools_enabled: string[];
  tools_disabled: string[];
  channels: PartnerChannelView[];
  soul: string;
  workspace: string;
  created_at: number;
  updated_at: number;
}

export interface PartnerListResponse {
  partners: Partner[];
}

export interface PartnerResponse {
  partner: Partner;
}

export type PartnerChannelFieldType =
  | "string"
  | "secret"
  | "bool"
  | "int"
  | "choice"
  | "string_list";

/** 渠道字段声明（后端 `ChannelField`）；前端只按 type 渲染，不认具体渠道字段名。 */
export interface PartnerChannelField {
  key: string;
  type: PartnerChannelFieldType;
  label: string;
  label_key: string;
  description: string;
  required: boolean;
  default: unknown;
  choices: string[] | null;
}

export interface PartnerChannelKindMeta {
  kind: string;
  display_name: string;
  mode: PartnerChannelView["mode"];
  fields: PartnerChannelField[];
}

export interface PartnerChannelSchemaResponse {
  channels: PartnerChannelKindMeta[];
  soul_template: string;
}

/** 伴侣的 IM 会话（`GET /partners/{id}/sessions`，字段同 Session）。 */
export interface PartnerSession {
  id: string;
  title: string;
  capability: string;
  model: string | null;
  partner_id: string | null;
  partner_conversation: string | null;
  /** 这条会话来自哪个渠道（feishu / weixin / qq）；老会话可能还是 null */
  partner_channel: string | null;
  language: string;
  created_at: number;
  updated_at: number;
}

export interface PartnerSessionsResponse {
  partner_id: string;
  partner_name: string;
  sessions: PartnerSession[];
}

/** `GET /partners/orphan-sessions`：伴侣已删、聊天记录还在库里的 IM 会话。 */
export interface PartnerOrphanSessionsResponse {
  sessions: PartnerSession[];
}

/** 一条 IM 消息（`GET /sessions/{id}` 的 messages；只读浏览用）。 */
export interface PartnerMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant" | "tool" | "system";
  content: string;
  thinking: string | null;
  tool_calls: Record<string, unknown>[];
  citations: Record<string, unknown>[];
  cost: Record<string, unknown> | null;
  metadata: Record<string, unknown>;
  created_at: number;
}

export interface PartnerSessionDetail extends PartnerSession {
  messages: PartnerMessage[];
}

/** `POST /partners/{id}/sessions/{sid}/reply`：代回复成功后落库的那条消息。 */
export interface PartnerReplyResponse {
  message: PartnerMessage;
}

export interface PartnerWeixinLogin {
  status: string;
  qrcode: string;
  qr_url: string;
  qr_image: string;
  verify_needed: boolean;
  error: string;
}

export interface PartnerWeixinLoginResponse {
  login: PartnerWeixinLogin;
}

export interface PartnerWeixinStatus {
  partner_id: string;
  enabled: boolean;
  logged_in: boolean;
  bot_id: string;
  status: "connected" | "logged_out" | "expired";
  last_error: string;
  polling: boolean;
  login: PartnerWeixinLogin;
}

export interface PartnerWeixinStatusResponse {
  status: PartnerWeixinStatus;
}

/** 学情分析：跨路径总览（节点进度与看板 PathStats 同口径）。 */
export interface AnalyticsOverview {
  paths: number;
  total_nodes: number;
  mastered: number; // 已过门
  learning: number; // 碰过但没过门
  not_started: number;
  due_reviews: number; // 已过门且到期（含逾期）
  total_attempts: number;
  correct_attempts: number; // score >= CORRECT_AT
  accuracy: number; // 0–1；没有作答记 0
  active_days: number; // 近 14 天里有作答的天数
}

/** 学情分析：一条路径的进度汇总。 */
export interface AnalyticsPathProgress {
  path_id: string;
  title: string;
  mode: string; // learn / consolidate
  total: number;
  mastered: number;
  learning: number;
  not_started: number;
  due: number;
  weak: number; // 作答过但没过门的节点数
  progress: number; // 0–1：已过门节点 / 总节点
}

/** 学情分析：按知识点 / 题型 / 难度聚合的一行（mastery 是题级 0–1）。 */
export interface AnalyticsDimensionStat {
  key: string;
  questions: number;
  attempted: number; // 作答过的题数
  attempts: number; // 作答次数
  correct: number; // 答对次数
  accuracy: number; // 0–1，按作答次数
  mastery: number; // 0–1，已作答题目的平均题级掌握度
  wrong_questions: number; // 错过的题数（wrong_count > 0）
}

/** 学情分析：跨路径薄弱点排行的一条（GET /api/v1/analytics/learning）。 */
export interface AnalyticsWeakPoint {
  rank: number;
  path_id: string;
  path_title: string;
  node_id: string;
  title: string;
  node_type: NodeType;
  gate_kind: GateKind;
  mastery: number;
  gate: number; // 定量门；定性记 0（靠 gate_kind 区分）
  gap: number;
  attempted: number; // 作答过的题数
  attempts: number; // 作答次数
  wrong: number; // 答错次数
  wrong_rate: number; // 0–1
  last_attempt_at: number | null;
  causes: string[]; // 该节点题目上已归因的错因键（questions.cause_*）
}

export interface AnalyticsErrorCauseItem {
  cause: string;
  count: number;
}

export interface AnalyticsErrorCauses {
  total_questions: number;
  wrong_questions: number;
  classified_questions: number;
  wrong_questions_without_causes: number;
  distribution: AnalyticsErrorCauseItem[];
}

export interface AnalyticsDiagnosis {
  content: string;
  language: string;
  generated_at: number;
  fingerprint: string;
}

export interface LearningAnalyticsReport {
  generated_at: number;
  has_data: boolean;
  overview: AnalyticsOverview;
  paths: AnalyticsPathProgress[];
  knowledge_points: AnalyticsDimensionStat[];
  question_types: AnalyticsDimensionStat[];
  difficulties: AnalyticsDimensionStat[];
  weak_points: AnalyticsWeakPoint[];
  error_causes: AnalyticsErrorCauses;
  diagnosis: AnalyticsDiagnosis | null;
  diagnosis_stale: boolean;
  language: string;
}

/** 问答风格预设（`GET /api/v1/personas`）：内置风格的当前生效提示词、默认文本与是否被覆盖。 */
export interface PersonaPresetInfo {
  id: string;
  text_zh: string;
  text_en: string;
  default_text_zh: string;
  default_text_en: string;
  overridden: boolean;
}

export interface PersonaPresetsResponse {
  personas: PersonaPresetInfo[];
}
