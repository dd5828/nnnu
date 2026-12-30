/** 对话引用（§7.1 一次性引用注入 / §7.21「+」引用菜单）的类型与编解码。
 *
 * 三种引用：笔记本记录、题库题目（P9），以及导入的第三方 CLI 历史会话（§7.12）。
 * 加第四种时下面**每一处联合与分支都要跟着动**（`RefEntry`/`PendingRef`/`refKey`/
 * `WireRefs`/`toWireRefs`/`normalizeRefs`，还有 `citations.ts:refTarget` 与两个 chip
 * 组件的图标分支）——漏一处就是「能选、发出去、回来不认」这类静默失效。
 *
 * 三种形状各管一段路，别混：
 * - `PendingRef`：输入区「+」菜单挑出来的**待发**引用（本地态，带展示用 label）；
 * - wire 形状（`toWireRefs`）：随 WS 载荷发的 `refs`，后端 `TurnRefs` 只认 id
 *   （字段必须在服务端显式声明，Pydantic `extra="ignore"` 会静默丢弃没声明的键，
 *   test_refs.py 有防回归用例）；
 * - `RefEntry`：消息 metadata 里的**发送时快照**（服务端 `_resolve_*` 写入），
 *   刷新后消息上的 chip 由它还原；`resolved=false` = 发送后目标被删，chip 渲染
 *   失效态、不跳转。
 *
 * 落点计算（entry → 深链）不在这儿：在 `citations.ts:refTarget`，与助手引文同一处，
 * 单测也在那边。本文件全是纯函数，单测见 tests/refs.test.ts。
 */

/** 消息 metadata 里的引用快照条目（对应服务端 snapshot 的形状，逐字段对齐）。 */
export type RefEntry =
  | {
      kind: "notebook_record";
      notebook_id: string;
      record_id: string;
      label: string;
      resolved: boolean;
    }
  | { kind: "question"; question_id: string; label: string; resolved: boolean }
  // 导入的第三方 CLI 历史会话（§7.12）：id 形如 imp-xxxxxxxx
  | { kind: "agent_session"; agent_session_id: string; label: string; resolved: boolean };

/** 待发引用（「+」菜单选出来的）：id 齐、label 给 chip 看。 */
export type PendingRef =
  | { kind: "notebook_record"; notebook_id: string; record_id: string; label: string }
  | { kind: "question"; question_id: string; label: string }
  | { kind: "agent_session"; agent_session_id: string; label: string };

/** 消息 metadata 里的附件快照（发送时由服务端写入，刷新后气泡上还原文件/图片）。 */
export interface MessageAttachment {
  id: string;
  name: string;
  mime: string | null;
}

/** 会话消息 metadata（后端 `Message.metadata` 是自由 dict：引用快照 + 附件快照）。 */
export interface MessageMetadata {
  refs?: RefEntry[];
  attachments?: MessageAttachment[];
}

/** 稳定空数组：传给 memo 组件时不破坏引用相等（`?? []` 每次都是新数组，会白重渲）。 */
export const EMPTY_REFS: RefEntry[] = [];
export const EMPTY_ATTACHMENTS: MessageAttachment[] = [];

/** 服务器 metadata（自由 dict）→ 规范附件快照：坏条目宽容跳过（老消息没有这个键）。 */
export function normalizeAttachments(metadata: unknown): MessageAttachment[] {
  if (typeof metadata !== "object" || metadata === null) {
    return [];
  }
  const raw = (metadata as { attachments?: unknown }).attachments;
  if (!Array.isArray(raw)) {
    return [];
  }
  const items: MessageAttachment[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) {
      continue;
    }
    const entry = item as Record<string, unknown>;
    if (typeof entry.id === "string" && entry.id !== "") {
      items.push({
        id: entry.id,
        name: typeof entry.name === "string" ? entry.name : entry.id,
        mime: typeof entry.mime === "string" ? entry.mime : null,
      });
    }
  }
  return items;
}

/** 去重键：同类看 id、异类不同键（记录 nbr-1 与题目 q-1 永不相撞）。 */
export function refKey(ref: PendingRef | RefEntry): string {
  if (ref.kind === "notebook_record") {
    return `notebook_record:${ref.record_id}`;
  }
  if (ref.kind === "question") {
    return `question:${ref.question_id}`;
  }
  return `agent_session:${ref.agent_session_id}`;
}

export interface WireRefs {
  notebooks: { notebook_id: string; record_id: string }[];
  questions: { question_id: string }[];
  // 导入会话与「历史会话引用」同款：服务端 `TurnRefs.agent_sessions` 就是 id 字符串数组
  agent_sessions: string[];
}

/** 待发引用 → WS 载荷的 `refs`：按类分组、只带 id（label 是本地展示用，不发）。 */
export function toWireRefs(refs: PendingRef[]): WireRefs {
  const wire: WireRefs = { notebooks: [], questions: [], agent_sessions: [] };
  for (const ref of refs) {
    if (ref.kind === "notebook_record") {
      wire.notebooks.push({ notebook_id: ref.notebook_id, record_id: ref.record_id });
    } else if (ref.kind === "question") {
      wire.questions.push({ question_id: ref.question_id });
    } else {
      wire.agent_sessions.push(ref.agent_session_id);
    }
  }
  return wire;
}

/** 待发引用 → 乐观消息的 metadata 快照：本地选的都当已解析（选的时候刚从列表里来）。 */
export function toSnapshotEntries(refs: PendingRef[]): RefEntry[] {
  return refs.map((ref): RefEntry => ({ ...ref, resolved: true }));
}

/** 服务器 metadata（自由 dict）→ 规范 `RefEntry[]`：坏条目宽容跳过
 *  （对齐服务端 `_refs_from_metadata` 的宽容语义，老消息/手改库都不炸）。 */
export function normalizeRefs(metadata: unknown): RefEntry[] {
  if (typeof metadata !== "object" || metadata === null) {
    return [];
  }
  const raw = (metadata as { refs?: unknown }).refs;
  if (!Array.isArray(raw)) {
    return [];
  }
  const entries: RefEntry[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) {
      continue;
    }
    const entry = item as Record<string, unknown>;
    const label = typeof entry.label === "string" ? entry.label : "";
    const resolved = entry.resolved === true;
    if (
      entry.kind === "notebook_record" &&
      typeof entry.record_id === "string" &&
      entry.record_id !== ""
    ) {
      entries.push({
        kind: "notebook_record",
        notebook_id: typeof entry.notebook_id === "string" ? entry.notebook_id : "",
        record_id: entry.record_id,
        label,
        resolved,
      });
    } else if (
      entry.kind === "question" &&
      typeof entry.question_id === "string" &&
      entry.question_id !== ""
    ) {
      entries.push({ kind: "question", question_id: entry.question_id, label, resolved });
    } else if (
      entry.kind === "agent_session" &&
      typeof entry.agent_session_id === "string" &&
      entry.agent_session_id !== ""
    ) {
      entries.push({
        kind: "agent_session",
        agent_session_id: entry.agent_session_id,
        label,
        resolved,
      });
    }
  }
  return entries;
}

/** 题干 → 单行 chip 标签（口径对齐服务端 `_question_label`：折空白、截 60 字）。 */
export function questionRefLabel(stem: string): string {
  const line = stem.replace(/\s+/g, " ").trim();
  return line.length > 60 ? `${line.slice(0, 60)}…` : line;
}
