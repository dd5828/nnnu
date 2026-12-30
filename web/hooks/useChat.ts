"use client";

/** 聊天状态（§4：WS 状态入 Zustand）：事件流归并成 ActiveTurn，终局后以服务器为事实源重取。 */

import { create } from "zustand";
import { useLanguageStore } from "@/i18n/language-store";
import { apiFetch } from "@/lib/api";
import { mergeMessages, messagesThroughLastUser } from "@/lib/chat-messages";
import {
  normalizeAttachments,
  normalizeRefs,
  refKey,
  toSnapshotEntries,
  toWireRefs,
  type MessageMetadata,
  type PendingRef,
} from "@/lib/refs";
import {
  CAPABILITY_MATH_ANIMATOR,
  CAPABILITY_RESEARCH,
  CAPABILITY_VISUALIZE,
  isKnownCapability,
  type AnimatorQuality,
  type ResearchDepth,
  type ResearchMode,
  type VisualizeRenderType,
} from "@/lib/capabilities";
import { ChatSocket, type SocketStatus } from "@/lib/ws";
import { CUSTOM_PERSONA, DEFAULT_PERSONA, normalizePersona } from "@/lib/personas";
import type {
  AskUserOption,
  CitationSource,
  CostSummaryPayload,
  StreamEventEnvelope,
} from "@/types/stream";

/** 随消息下发的回合参数（§7.6）：服务端 `TurnRequest.config` 是直通的自由 dict，
 *  能力自己从里面取自己认识的键——研究档位、模式，以及确认按钮的 `research_action`。 */
export type TurnConfig = Record<string, string>;

export interface AttachmentRef {
  id: string;
  name: string;
  mime: string | null;
}

export interface SessionMeta {
  id: string;
  title: string;
  capability: string;
  created_at: number;
  updated_at: number;
}

export interface UiToolCall {
  name: string;
  call_id: string;
  args: Record<string, unknown>;
  ok: boolean | null; // null = 执行中
  summary: string;
  detail: Record<string, unknown> | null; // 结构化展示数据（如 imagegen 的 data URI）
  /** 执行中滚动的进度（§6.1 tool_progress，目前只有 MCP 工具报）：只在实时回合里活着，
   *  不落库——它是「正在干什么」，不是结果，刷新后还挂着一句两小时前的进度反而更糊涂。 */
  progress: string;
  /** 子代理咨询的实时活动流（§7.12，`consult_subagent` 工具卡里展开看）：
   *  同样是「过程」，落库的只有工具结果那一句，刷新后不留。 */
  activity: UiSubagentLine[];
}

/** 活动流的「回合外交接」缓存：`done` 一到 `active` 就清空、消息从服务端重取（那边没有
 *  活动流），不接一把的话，用户刚看着子代理跑完、主模型一收尾，卡里那段过程凭空就没了。
 *  只活在客户端这一次页面生命周期里（刷新照旧只剩结论），键是 `call_id`——服务端生成、
 *  全局唯一，所以不用按会话清。 */
const subagentActivity = new Map<string, UiSubagentLine[]>();

/** 子代理活动流的一行（§7.12 `subagent_event` 的载荷形状，逐字段对齐契约）。
 *
 * `block_id` 是身份：正文块会随增量反复到达，**同 id 覆盖写**（服务端发的是当前
 * 全文快照，前端不再自己拼），不同 id 按到达顺序追加。 */
export interface UiSubagentLine {
  block_id: string;
  kind: string; // block | thinking | tool | tool_result | status
  text: string;
  name: string;
  args: Record<string, unknown> | null;
  ok: boolean | null;
}

export interface UiMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  thinking: string | null;
  tool_calls: UiToolCall[];
  citations: CitationSource[];
  cost: { tokens: number; cost: number } | null;
  created_at: number;
  /** 引用快照（§7.1）：发送时落库、刷新后还原消息上的 chips；助手消息为空。 */
  metadata: MessageMetadata;
}

export interface AskUserPrompt {
  question: string;
  options: AskUserOption[];
  ask_id: string;
  /** 卡片是否收自由文本（定性评定要学习者自己写一段讲解） */
  allowFreeText: boolean;
  /** 服务端拼的展示副标题（如「节点《…》· 第 2/3 题」），空则不渲染 */
  context: string;
}

export interface ActiveTurn {
  turnId: string;
  sessionId: string | null;
  model: string | null;
  stage: string | null;
  /** 本回合已观测到的阶段（§7.3 步骤条）：去重保序，多阶段能力依次点亮 */
  stages: string[];
  thinking: string;
  content: string;
  toolCalls: Record<string, UiToolCall>;
  citations: CitationSource[];
  cost: { tokens: number; cost: number } | null;
  askUser: AskUserPrompt | null;
  warning: string | null;
  terminal: boolean;
}

function emptyTurn(turnId: string, sessionId: string | null, model: string | null): ActiveTurn {
  return {
    turnId,
    sessionId,
    model,
    stage: null,
    stages: [],
    thinking: "",
    content: "",
    toolCalls: {},
    citations: [],
    cost: null,
    askUser: null,
    warning: null,
    terminal: false,
  };
}

interface ChatState {
  socketStatus: SocketStatus;
  sessions: SessionMeta[];
  sessionId: string | null;
  messages: UiMessage[];
  active: ActiveTurn | null;
  topError: string | null;
  /** 会话级知识库选择（§7.9 粘性）：随每条消息发给后端，由后端全量替换并落库 */
  kbIds: string[];
  /** 会话级模型选择（§6.10 粘性，'provider:model'）：null = 跟随设置默认 */
  modelRef: string | null;
  /** 会话级能力选择（§6.4 粘性）：见 lib/capabilities 的能力清单，随每条消息下发并落库 */
  capability: string;
  /** 会话级问答风格（§7.1 粘性）：预设 id / custom / null=默认；随每条消息下发并落库 */
  persona: string | null;
  personaDescription: string | null;
  /** 深度研究档位与产出模式（§7.6）：只在 capability=deep_research 时用得上，
   *  同样随每条消息的 config 下发（服务端按它拆子问题、选成稿提示词） */
  researchDepth: ResearchDepth;
  researchMode: ResearchMode;
  /** 可视化渲染类型（§7.7）：'auto' = 让分析段自己挑；只在 capability=visualize 时下发 */
  visualizeRenderType: VisualizeRenderType;
  /** 数学动画画质（§7.8）：只在 capability=math_animator 时下发 */
  animatorQuality: AnimatorQuality;
  /** 待发引用（§7.1「+」菜单挑的）：随下一条消息一次性注入，发完即清 */
  pendingRefs: PendingRef[];
  /** 会话级子代理连接选择（§7.12 粘性）：null = 没选（后端按「唯一那条」自动挑） */
  agentConnection: string | null;

  init: () => void;
  refreshSessions: () => Promise<void>;
  ensureSession: () => Promise<string>;
  newSession: () => Promise<void>;
  selectSession: (id: string) => Promise<void>;
  attachSession: (id: string) => void;
  goHome: () => void;
  setKbIds: (ids: string[]) => void;
  setModelRef: (ref: string | null) => void;
  setAgentConnection: (id: string | null) => void;
  setCapability: (value: string) => void;
  setPersona: (persona: string | null, description?: string | null) => void;
  setResearchDepth: (value: ResearchDepth) => void;
  setResearchMode: (value: ResearchMode) => void;
  setVisualizeRenderType: (value: VisualizeRenderType) => void;
  setAnimatorQuality: (value: AnimatorQuality) => void;
  addPendingRef: (ref: PendingRef) => void;
  removePendingRef: (ref: PendingRef) => void;
  clearPendingRefs: () => void;
  renameSession: (id: string, title: string) => Promise<void>;
  deleteSession: (id: string) => Promise<void>;
  send: (text: string, attachments: AttachmentRef[], extraConfig?: TurnConfig) => Promise<void>;
  stop: () => void;
  regenerate: () => void;
  replyAskUser: (answer: string) => void;
  clearTopError: () => void;
}

const socket = new ChatSocket();
let initialized = false;

/** 上次停留的会话（localStorage）：刷新/重开页面自动回到原地，回合中断也能 resume 补发。 */
const LAST_SESSION_KEY = "nnnu-last-session";

function readLastSession(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage.getItem(LAST_SESSION_KEY);
  } catch {
    return null; // 私隐模式等存储不可用：当没有记忆
  }
}

function writeLastSession(id: string | null): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    if (id) {
      window.localStorage.setItem(LAST_SESSION_KEY, id);
    } else {
      window.localStorage.removeItem(LAST_SESSION_KEY);
    }
  } catch {
    // 存储不可用就只影响「刷新回原地」，不影响主流程
  }
}

/** 卡片选项归一：契约形状是 {label, description}；裸字符串（旧模型输出）兜成 label-only。 */
function normalizeAskOptions(raw: unknown): AskUserOption[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw
    .map((item) => {
      if (typeof item === "string") {
        return { label: item, description: "" };
      }
      const record = (item ?? {}) as Record<string, unknown>;
      return {
        label: String(record.label ?? ""),
        description: String(record.description ?? ""),
      };
    })
    .filter((option) => option.label !== "");
}

/** 服务器消息 → UI 消息：tool_calls 落库是 done 事件的 ToolTrace 形状
 *（tool_name 键），与实时回合的 UiToolCall（name 键）不同，这里归一化。 */
function toUiMessages(raw: RawMessage[]): UiMessage[] {
  return raw.map((message) => {
    const refs = normalizeRefs(message.metadata);
    const attachments = normalizeAttachments(message.metadata);
    const metadata: MessageMetadata = {};
    if (refs.length > 0) {
      metadata.refs = refs;
    }
    if (attachments.length > 0) {
      metadata.attachments = attachments;
    }
    return {
      id: message.id,
      role: message.role,
      content: message.content ?? "",
      thinking: message.thinking ?? null,
      tool_calls: (message.tool_calls ?? []).map((call) => ({
        name: String(call.tool_name ?? call.name ?? "tool"),
        call_id: String(call.call_id ?? ""),
        args: (call.args as Record<string, unknown>) ?? {},
        ok: typeof call.ok === "boolean" ? call.ok : null,
        summary: String(call.summary ?? ""),
        // 小结构 detail 也落库（答题结果卡刷新后仍是卡）；超限的没落，用 null 兜住
        detail: (call.detail as Record<string, unknown>) ?? null,
        progress: "", // 进度不落库：历史消息里没这回事
        // 活动流同理不落库，但本回合刚跑出来的那一份从缓存里接回来（见 subagentActivity）
        activity: subagentActivity.get(String(call.call_id ?? "")) ?? [],
      })),
      citations: message.citations ?? [],
      cost: message.cost ?? null,
      created_at: message.created_at,
      metadata,
    };
  });
}

interface RawMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  thinking: string | null;
  tool_calls: {
    tool_name?: string;
    name?: string;
    call_id?: string;
    args?: unknown;
    ok?: unknown;
    summary?: unknown;
    detail?: unknown; // 只落小结构（见 core/agent_loop.py 的 8KB 上限）
  }[];
  citations: CitationSource[];
  cost: { tokens: number; cost: number } | null;
  created_at: number;
  /** 自由 dict（服务端 Message.metadata）：目前只有引用快照，宽容解析见 normalizeRefs。 */
  metadata?: unknown;
}

/** hydrateKb/hydrateModel/hydrateCapability/hydrateAgent/hydratePersona：切会话时顺带水合库、
 * 模型、能力、子代理连接与问答风格选择；回合结束的重取不带——用户可能刚改过选择，服务器
 * 那边还是本回合发过去的旧值，回灌会把用户的改动抹掉（能力尤其：mid-turn 改不了，但下
 * 一回合前改得动）。 */
async function refreshMessages(
  set: (fn: (s: ChatState) => Partial<ChatState>) => void,
  sessionId: string,
  {
    hydrateKb = false,
    hydrateModel = false,
    hydrateCapability = false,
    hydrateAgent = false,
    hydratePersona = false,
  }: {
    hydrateKb?: boolean;
    hydrateModel?: boolean;
    hydrateCapability?: boolean;
    hydrateAgent?: boolean;
    hydratePersona?: boolean;
  } = {}
): Promise<void> {
  try {
    const detail = await apiFetch<{
      messages: RawMessage[];
      kb_ids?: string[];
      model?: string | null;
      capability?: string;
      agent_connection?: string | null;
      persona?: string | null;
      persona_description?: string | null;
    }>(`/api/v1/sessions/${sessionId}`);
    set((s) => ({
      // 按 id 复用没变的旧消息对象：终局重取时 memo 过的历史消息原地不动，
      // 不然每回合结束全列表都要重新 parse 一遍 Markdown（长会话肉眼可见卡一下）
      messages: mergeMessages(s.messages, toUiMessages(detail.messages ?? [])),
      ...(hydrateKb ? { kbIds: detail.kb_ids ?? [] } : {}),
      ...(hydrateModel ? { modelRef: detail.model ?? null } : {}),
      // 已下线能力的历史会话（解题/出题）回落 chat：本地选择器与后端注册表都没有这个名字
      ...(hydrateCapability
        ? {
            capability: isKnownCapability(detail.capability ?? "")
              ? (detail.capability as string)
              : "chat",
          }
        : {}),
      ...(hydratePersona
        ? {
            persona: normalizePersona(detail.persona),
            personaDescription: detail.persona_description ?? null,
          }
        : {}),
      // 粘性选中的子代理连接可能在别处被删了：这里照实回填，选择器自己把悬空值显示成未选
      ...(hydrateAgent ? { agentConnection: detail.agent_connection ?? null } : {}),
    }));
  } catch {
    // 会话已被删除等：保留本地视图
  }
}

function bindSocket(
  set: (fn: (s: ChatState) => Partial<ChatState>) => void,
  get: () => ChatState
): void {
  socket.onStatus((status) => set(() => ({ socketStatus: status })));
  socket.onEvent((env: StreamEventEnvelope) => {
    const payload = env.payload as Record<string, unknown>;
    const state = get();
    const turn = state.active;
    switch (env.type) {
      case "turn_start":
        // 已经离开这条会话（回首页/切到别的会话）后才飘来的开始帧不能把视图拽回去
        if (env.session_id && env.session_id !== state.sessionId) {
          break;
        }
        set(() => ({
          sessionId: env.session_id ?? state.sessionId,
          active: emptyTurn(env.turn_id, env.session_id, (payload.model as string | null) ?? null),
        }));
        break;
      case "status":
        if (turn && env.turn_id === turn.turnId) {
          const stageKey = (payload.stage as string) ?? "";
          set(() => ({
            active: {
              ...turn,
              stage: ((payload.message as string) || stageKey) ?? null,
              // 步骤条按观测顺序点亮（多阶段能力；重复的 stage 不重复入列）
              stages:
                stageKey && !turn.stages.includes(stageKey)
                  ? [...turn.stages, stageKey]
                  : turn.stages,
            },
          }));
        }
        break;
      case "thinking_delta":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({
            active: { ...turn, thinking: turn.thinking + ((payload.text as string) ?? "") },
          }));
        }
        break;
      case "thinking_done":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({ active: { ...turn, thinking: (payload.text as string) ?? turn.thinking } }));
        }
        break;
      case "content_delta":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({
            active: { ...turn, content: turn.content + ((payload.text as string) ?? "") },
          }));
        }
        break;
      case "content_done":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({
            active: { ...turn, content: (payload.full_text as string) ?? turn.content },
          }));
        }
        break;
      case "tool_call": {
        if (turn && env.turn_id === turn.turnId) {
          const callId = String(payload.call_id ?? "");
          const next = { ...turn, toolCalls: { ...turn.toolCalls } };
          next.toolCalls[callId] = {
            name: String(payload.tool_name ?? "tool"),
            call_id: callId,
            args: (payload.args as Record<string, unknown>) ?? {},
            ok: null,
            summary: "",
            detail: null,
            progress: "",
            activity: [],
          };
          set(() => ({ active: next }));
        }
        break;
      }
      case "tool_progress": {
        // 覆盖不追加：进度是「现在到哪儿了」，攒起来会越滚越长，卡片上只剩噪音
        const callId = String(payload.call_id ?? "");
        const call = turn?.toolCalls[callId];
        if (turn && env.turn_id === turn.turnId && call) {
          const next = { ...turn, toolCalls: { ...turn.toolCalls } };
          next.toolCalls[callId] = { ...call, progress: String(payload.text ?? "") };
          set(() => ({ active: next }));
        }
        break;
      }
      case "subagent_event": {
        // 子代理活动（§7.12）：挂在主回合上，按 call_id 归到那张工具卡里。
        // 同 block_id = 同一块正文的新快照，**覆盖**不追加（服务端已累积全文，见
        // subagents/claude_code.py 模块头）；新 id 才追加，顺序即到达顺序。
        const callId = String(payload.call_id ?? "");
        const call = turn?.toolCalls[callId];
        if (turn && env.turn_id === turn.turnId && call) {
          const line: UiSubagentLine = {
            block_id: String(payload.block_id ?? ""),
            kind: String(payload.kind ?? ""),
            text: String(payload.text ?? ""),
            name: String(payload.name ?? ""),
            args: (payload.args as Record<string, unknown> | null) ?? null,
            ok: typeof payload.ok === "boolean" ? payload.ok : null,
          };
          const index = call.activity.findIndex((item) => item.block_id === line.block_id);
          const activity =
            index >= 0
              ? call.activity.map((item, at) => (at === index ? line : item))
              : [...call.activity, line];
          const next = { ...turn, toolCalls: { ...turn.toolCalls } };
          next.toolCalls[callId] = { ...call, activity };
          // 顺手存一份给回合结束后的那次重取用（见 subagentActivity 的注释）
          subagentActivity.set(callId, activity);
          set(() => ({ active: next }));
        }
        break;
      }
      case "tool_result": {
        if (turn && env.turn_id === turn.turnId) {
          const callId = String(payload.call_id ?? "");
          const call = turn.toolCalls[callId];
          if (call) {
            const next = { ...turn, toolCalls: { ...turn.toolCalls } };
            next.toolCalls[callId] = {
              ...call,
              ok: Boolean(payload.ok),
              summary: String(payload.summary ?? ""),
              detail: (payload.detail as Record<string, unknown>) ?? null,
            };
            set(() => ({ active: next }));
          }
        }
        break;
      }
      case "citation":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({
            active: { ...turn, citations: (payload.sources as CitationSource[]) ?? [] },
          }));
        }
        break;
      case "ask_user":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({
            active: {
              ...turn,
              askUser: {
                question: String(payload.question ?? ""),
                // 选项是 {label, description} 对象（§12.1 契约）；宽容旧形状的裸字符串
                options: normalizeAskOptions(payload.options),
                ask_id: String(payload.ask_id ?? ""),
                allowFreeText: Boolean(payload.allow_free_text),
                context: String(payload.context ?? ""),
              },
            },
          }));
        }
        break;
      case "warning":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({ active: { ...turn, warning: String(payload.message ?? "") } }));
        }
        break;
      case "cost_summary":
        if (turn && env.turn_id === turn.turnId) {
          const summary = payload as unknown as CostSummaryPayload;
          set(() => ({
            active: { ...turn, cost: { tokens: summary.tokens ?? 0, cost: summary.cost ?? 0 } },
          }));
        }
        break;
      case "error":
        if (turn && env.turn_id === turn.turnId) {
          set(() => ({
            active: { ...turn, warning: String(payload.message ?? ""), terminal: true },
          }));
        } else {
          set(() => ({ topError: String(payload.message ?? "") }));
          // 服务端拒了请求（error 帧不带 turn_id，如 regenerate 被回合互斥挡下）：
          // 本地可能已经先动过消息（乐观删除），拉一次服务器状态把视图对齐回来
          const sid = env.session_id ?? state.sessionId;
          if (sid && sid === state.sessionId) {
            void refreshMessages(set, sid);
          }
        }
        break;
      case "done":
      case "stopped":
        set(() => ({ active: null }));
        if (env.session_id) {
          // 旧会话的收尾帧不往当前视图（可能已是空态首页或别的会话）里灌消息
          if (env.session_id === get().sessionId) {
            void refreshMessages(set, env.session_id);
          }
          void refreshSessions(set);
        }
        break;
      case "heartbeat":
      default:
        break;
    }
  });
}

async function refreshSessions(
  set: (fn: (s: ChatState) => Partial<ChatState>) => void
): Promise<boolean> {
  try {
    const data = await apiFetch<{ sessions: SessionMeta[] }>("/api/v1/sessions");
    set(() => ({ sessions: data.sessions ?? [] }));
    return true;
  } catch {
    // 后端未起：保留现有列表，状态由健康条体现
    return false;
  }
}

export const useChatStore = create<ChatState>()((set, get) => ({
  socketStatus: "closed",
  sessions: [],
  sessionId: null,
  messages: [],
  active: null,
  topError: null,
  kbIds: [],
  modelRef: null,
  capability: "chat",
  persona: DEFAULT_PERSONA,
  personaDescription: null,
  researchDepth: "standard",
  researchMode: "report",
  visualizeRenderType: "auto",
  animatorQuality: "medium",
  pendingRefs: [],
  agentConnection: null,

  init: () => {
    if (initialized) {
      return;
    }
    initialized = true;
    bindSocket(set, get);
    const stored = readLastSession();
    if (!stored) {
      socket.connect(null);
      void refreshSessions(set);
      return;
    }
    // 先按记忆里的会话连上（resume 排队在 outbox 里），再核对它在服务器上还在不在
    set(() => ({ sessionId: stored }));
    socket.connect(stored);
    void refreshSessions(set).then((ok) => {
      if (!ok) {
        return; // 后端没起：保留这个会话，等连上以后照常可用
      }
      if (!get().sessions.some((session) => session.id === stored)) {
        socket.setSession(null);
        writeLastSession(null);
        set(() => ({ sessionId: null, messages: [] }));
        return;
      }
      void refreshMessages(set, stored, {
        hydrateKb: true,
        hydrateModel: true,
        hydrateCapability: true,
        hydrateAgent: true,
        hydratePersona: true,
      });
      // 上次刷新时回合还在跑：resume 从头上补发，聊天区接着流
      socket.resume(stored);
    });
  },

  refreshSessions: async () => {
    await refreshSessions(set);
  },

  newSession: async () => {
    const session = await apiFetch<SessionMeta>("/api/v1/sessions", {
      method: "POST",
      body: JSON.stringify({
        capability: get().capability,
        language: useLanguageStore.getState().lang,
        persona: get().persona,
        persona_description: get().persona === CUSTOM_PERSONA ? get().personaDescription : null,
      }),
    });
    socket.setSession(session.id);
    // 能力选择不清：那是输入区里的一档「模式」，用户没换就一直是它（切已有会话才水合）
    set(() => ({
      sessionId: session.id,
      messages: [],
      active: null,
      kbIds: [],
      modelRef: null,
      agentConnection: null,
    }));
    writeLastSession(session.id);
    await refreshSessions(set);
  },

  ensureSession: async () => {
    const current = get().sessionId;
    if (current) {
      return current;
    }
    const session = await apiFetch<SessionMeta>("/api/v1/sessions", {
      method: "POST",
      body: JSON.stringify({
        capability: get().capability,
        language: useLanguageStore.getState().lang,
        persona: get().persona,
        persona_description: get().persona === CUSTOM_PERSONA ? get().personaDescription : null,
      }),
    });
    socket.setSession(session.id);
    // 不动 kbIds/modelRef/capability/persona：空状态页上用户可以先把库、模型、能力和风格
    // 选好再发第一条消息，这里清掉的话选择会被静默吞掉（会话建出来时选择照常随消息下发）
    set(() => ({ sessionId: session.id }));
    writeLastSession(session.id);
    await refreshSessions(set);
    return session.id;
  },

  selectSession: async (id: string) => {
    const { active } = get();
    if (active) {
      return; // 回合进行中不允许切会话（§6.8 同会话互斥，切走会看不到结果）
    }
    socket.setSession(id);
    set(() => ({ sessionId: id, active: null, topError: null }));
    writeLastSession(id);
    await refreshMessages(set, id, {
      hydrateKb: true,
      hydrateModel: true,
      hydrateCapability: true,
      hydrateAgent: true,
      hydratePersona: true,
    });
  },

  attachSession: (id: string) => {
    // REST 起的回合（学习会话、regenerate 式端点）不会自己进订阅：显式 resume 一次，
    // 从本会话已收到的最新 seq 往后补（同会话重复 attach 不会把正文灌两遍）
    socket.resume(id);
    set(() => ({ sessionId: id, topError: null }));
    // 回合刚起：用户那条消息已经落库了（编排器先落消息再流式），先取回来，
    // 免得讲解在流、用户看不到自己发的那句；顺带水合会话的问答风格
    void refreshMessages(set, id, { hydratePersona: true });
  },

  goHome: () => {
    // 回到空态首页（顶部「首页」入口 / 站内再回 `/`）：只是离开当前会话视图，
    // 不删数据；清掉「上次停留的会话」，让首页显示欢迎与推荐而不是旧会话。
    socket.setSession(null);
    writeLastSession(null);
    set(() => ({
      sessionId: null,
      messages: [],
      active: null,
      topError: null,
      kbIds: [],
      modelRef: null,
      agentConnection: null,
    }));
  },

  setKbIds: (ids: string[]) => set(() => ({ kbIds: ids })),

  setModelRef: (ref: string | null) => set(() => ({ modelRef: ref })),

  setAgentConnection: (id: string | null) => set(() => ({ agentConnection: id })),

  setCapability: (value: string) => set(() => ({ capability: value })),

  setPersona: (persona, description) => {
    const next = persona === CUSTOM_PERSONA ? CUSTOM_PERSONA : normalizePersona(persona);
    const text = (description ?? "").trim();
    set(() => ({
      // 自定义风格必须有描述（后端校验）；空描述时回落默认，别把坏值发给后端
      persona: next === CUSTOM_PERSONA && !text ? null : next,
      personaDescription: next === CUSTOM_PERSONA && text ? text : null,
    }));
  },

  setResearchDepth: (value: ResearchDepth) => set(() => ({ researchDepth: value })),

  setResearchMode: (value: ResearchMode) => set(() => ({ researchMode: value })),

  setVisualizeRenderType: (value: VisualizeRenderType) =>
    set(() => ({ visualizeRenderType: value })),

  setAnimatorQuality: (value: AnimatorQuality) => set(() => ({ animatorQuality: value })),

  addPendingRef: (ref: PendingRef) => {
    const { pendingRefs } = get();
    if (pendingRefs.some((item) => refKey(item) === refKey(ref))) {
      return;
    }
    set(() => ({ pendingRefs: [...pendingRefs, ref] }));
  },

  removePendingRef: (ref: PendingRef) => {
    const key = refKey(ref);
    set((s) => ({ pendingRefs: s.pendingRefs.filter((item) => refKey(item) !== key) }));
  },

  clearPendingRefs: () => set(() => ({ pendingRefs: [] })),

  renameSession: async (id: string, title: string) => {
    await apiFetch(`/api/v1/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
    await refreshSessions(set);
  },

  deleteSession: async (id: string) => {
    await apiFetch(`/api/v1/sessions/${id}`, { method: "DELETE" });
    if (get().sessionId === id) {
      socket.setSession(null);
      writeLastSession(null);
      set(() => ({
        sessionId: null,
        messages: [],
        active: null,
        kbIds: [],
        modelRef: null,
        agentConnection: null,
      }));
    }
    await refreshSessions(set);
  },

  send: async (text: string, attachments: AttachmentRef[], extraConfig?: TurnConfig) => {
    const pendingRefs = get().pendingRefs;
    if (!text.trim() && attachments.length === 0 && pendingRefs.length === 0) {
      return; // 引用也算内容：只带一条引用提问是合法的一条消息（「看看这条记录」）
    }
    const sid = await get().ensureSession();
    const metadata: MessageMetadata = {};
    if (pendingRefs.length > 0) {
      metadata.refs = toSnapshotEntries(pendingRefs);
    }
    if (attachments.length > 0) {
      metadata.attachments = attachments.map(({ id, name, mime }) => ({ id, name, mime }));
    }
    // 本地先贴出用户气泡（服务器落库后终局重取会替换为正式消息）
    const optimistic: UiMessage = {
      id: `local-${Date.now()}`,
      role: "user",
      content: text,
      thinking: null,
      tool_calls: [],
      citations: [],
      cost: null,
      created_at: Date.now() / 1000,
      metadata,
    };
    // 引用发完即清（一次性语义，§7.1）；清空和贴消息同一次 set，弹层不会闪一帧空 chips
    set((s) => ({ messages: [...s.messages, optimistic], topError: null, pendingRefs: [] }));
    socket.send({
      type: "chat",
      session_id: sid,
      message: text,
      attachments: attachments.map((a) => ({ id: a.id, name: a.name, mime: a.mime })),
      // 引用（§7.1）：按类分组全量下发，后端发送时一次性解析注入并落进消息 metadata
      refs: toWireRefs(pendingRefs),
      // 知识库选择随消息全量下发（§7.9 粘性）：空数组也是明确意思——取消全部选择
      kb_ids: get().kbIds,
      // 模型选择同款全量下发（§6.10 粘性）：null 也是明确意思——跟随设置默认
      model: get().modelRef,
      // 子代理连接同款（§7.12 粘性）：null 也是明确意思——取消选中，由后端自动挑
      agent_connection: get().agentConnection,
      // 能力同款（§6.4 粘性）：后端按请求里的值跑本回合并写回会话
      capability: get().capability,
      // 问答风格同款（§7.1 粘性）：null 也是明确意思——清除会话风格，回到默认通用助手
      persona: get().persona,
      persona_description: get().persona === CUSTOM_PERSONA ? get().personaDescription : null,
      // 回合参数（§7.6）：档位/模式**只在研究能力下发**——config.mode 是各能力共用的键名，
      // 只发给认得它的能力，免得别的能力拿到不认识的键被判成非法参数。
      // 确认按钮那次再叠一个 research_action（extraConfig 由调用方给）
      config: {
        ...(get().capability === CAPABILITY_RESEARCH
          ? { depth: get().researchDepth, mode: get().researchMode }
          : {}),
        // 可视化同理：render_type 是它独有的键，只在它这档下发（'auto' 也是合法值）
        ...(get().capability === CAPABILITY_VISUALIZE
          ? { render_type: get().visualizeRenderType }
          : {}),
        ...(get().capability === CAPABILITY_MATH_ANIMATOR
          ? { quality: get().animatorQuality }
          : {}),
        ...extraConfig,
      },
      language: useLanguageStore.getState().lang,
    });
  },

  stop: () => {
    const { active } = get();
    if (active) {
      socket.send({ type: "stop", turn_id: active.turnId });
    }
  },

  regenerate: () => {
    const { sessionId, messages } = get();
    if (!sessionId) {
      return;
    }
    // 乐观删除（§6.8 语义对齐）：旧回复先本地切掉，新回合流式期间不残留。
    // 请求被服务端拒（error 帧）/终局重取时都会从服务器拉回真实状态，自愈。
    const sliced = messagesThroughLastUser(messages);
    if (sliced) {
      set(() => ({ messages: sliced }));
    }
    socket.send({ type: "regenerate", session_id: sessionId });
  },

  replyAskUser: (answer: string) => {
    const { active } = get();
    if (!active?.askUser) {
      return;
    }
    socket.send({
      type: "ask_user_reply",
      turn_id: active.turnId,
      ask_id: active.askUser.ask_id,
      answer,
    });
    set(() => ({ active: { ...active, askUser: null } }));
  },

  clearTopError: () => set(() => ({ topError: null })),
}));
