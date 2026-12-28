/** WebSocket 客户端（§7.20）：自动重连（指数退避）+ 心跳看护 + resume 断点补发 + 离线排队。 */

import type { StreamEventEnvelope } from "@/types/stream";

export type SocketStatus = "connecting" | "open" | "reconnecting" | "closed";

const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 15000;
const HEARTBEAT_TIMEOUT_MS = 60_000; // 60s 没收到任何消息就当死连接（服务器 30s 心跳）
const OUTBOX_MAX = 20; // 离线排队上限，防无界增长

export class ChatSocket {
  private ws: WebSocket | null = null;
  private opening = false;
  private manuallyClosed = false;
  private reconnectAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private lastReceivedAt = 0;
  private lastSeq = 0;
  private turnId = "";
  private sessionId: string | null = null;
  private outbox: Record<string, unknown>[] = [];
  private eventListeners = new Set<(env: StreamEventEnvelope) => void>();
  private statusListeners = new Set<(status: SocketStatus) => void>();
  private currentStatus: SocketStatus = "closed";

  get status(): SocketStatus {
    return this.currentStatus;
  }

  onEvent(listener: (env: StreamEventEnvelope) => void): () => void {
    this.eventListeners.add(listener);
    return () => this.eventListeners.delete(listener);
  }

  onStatus(listener: (status: SocketStatus) => void): () => void {
    this.statusListeners.add(listener);
    listener(this.currentStatus);
    return () => this.statusListeners.delete(listener);
  }

  private setStatus(status: SocketStatus): void {
    if (this.currentStatus === status) {
      return;
    }
    this.currentStatus = status;
    for (const listener of this.statusListeners) {
      listener(status);
    }
  }

  /** 连接（幂等：已连/正在连时无操作）；sessionId 供重连后 resume 用。 */
  connect(sessionId: string | null = null): void {
    this.sessionId = sessionId;
    if (
      this.opening ||
      (this.ws &&
        (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING))
    ) {
      return;
    }
    this.manuallyClosed = false;
    this.open();
  }

  /** 切换当前会话（影响重连时的 resume 目标）。 */
  setSession(sessionId: string | null): void {
    this.sessionId = sessionId;
  }

  /** 订阅一个已经在跑的回合（§7.20）：REST 起的回合（如学习会话）不会被自动带进来。
   *
   * `after_seq` 取「本会话已收到的最新 seq」，没有就从头重放——同一个会话重复订阅时
   * 才不会把已经渲染过的正文再灌一遍。 */
  resume(sessionId: string, afterSeq: number | null = null): void {
    const from = afterSeq ?? (sessionId === this.sessionId ? this.lastSeq : 0);
    this.setSession(sessionId);
    this.send({ type: "resume", session_id: sessionId, after_seq: from });
  }

  send(message: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(message));
      return;
    }
    // 离线排队：重连成功后按序补发（chat/stop/regenerate 等；ping 不值得排队）
    if (message.type !== "ping" && this.outbox.length < OUTBOX_MAX) {
      this.outbox.push(message);
    }
  }

  close(): void {
    this.manuallyClosed = true;
    this.clearTimers();
    this.ws?.close();
    this.ws = null;
    this.setStatus("closed");
  }

  private clearTimers(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private open(): void {
    this.opening = true;
    this.clearTimers();
    this.setStatus(this.reconnectAttempt === 0 ? "connecting" : "reconnecting");
    void this.fetchToken().then((token) => {
      this.opening = false;
      if (this.manuallyClosed) {
        return;
      }
      const protocol = window.location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${protocol}://${window.location.host}/api/v1/ws`);
      this.ws = ws;

      ws.onopen = () => {
        this.reconnectAttempt = 0;
        this.setStatus("open");
        // §11.5 首帧握手令牌：服务端要求第一帧是 auth，之后才收业务帧
        ws.send(JSON.stringify({ type: "auth", token }));
        // 断点补发（§7.20）：回合中断线 → 按本回合已收到的 seq 重放
        if (this.sessionId && this.lastSeq > 0) {
          ws.send(
            JSON.stringify({ type: "resume", session_id: this.sessionId, after_seq: this.lastSeq })
          );
        }
        while (this.outbox.length > 0) {
          ws.send(JSON.stringify(this.outbox.shift()));
        }
      };
      this.bindSocket(ws);
    });
  }

  /** 建连前领一次性握手令牌（§11.5）；拿不到就返回空串，让服务端拒绝后走重连。 */
  private async fetchToken(): Promise<string> {
    try {
      const response = await fetch("/api/v1/ws-token", {
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!response.ok) {
        return "";
      }
      const payload = (await response.json()) as { token?: unknown };
      return typeof payload.token === "string" ? payload.token : "";
    } catch {
      return "";
    }
  }

  private bindSocket(ws: WebSocket): void {
    ws.onmessage = (event: MessageEvent<string>) => {
      this.lastReceivedAt = Date.now();
      let env: StreamEventEnvelope;
      try {
        env = JSON.parse(event.data) as StreamEventEnvelope;
      } catch {
        return;
      }
      // seq 按回合从 1 起（§7.20）：换回合清零重算，回合终局不再 resume
      if (env.turn_id && env.turn_id !== this.turnId) {
        this.turnId = env.turn_id;
        this.lastSeq = 0;
      }
      if (env.seq > 0) {
        this.lastSeq = env.seq;
      }
      if (env.type === "done" || env.type === "error" || env.type === "stopped") {
        this.turnId = "";
        this.lastSeq = 0;
      }
      for (const listener of this.eventListeners) {
        listener(env);
      }
    };
    ws.onclose = () => {
      this.setStatus(this.manuallyClosed ? "closed" : "reconnecting");
      if (!this.manuallyClosed) {
        this.scheduleReconnect();
      }
    };
    ws.onerror = () => {
      // 不直接处理：close 事件随后到达，统一走重连
    };
    // 心跳看护：超时无消息 → 主动断开，触发重连
    this.heartbeatTimer = setInterval(() => {
      if (this.lastReceivedAt > 0 && Date.now() - this.lastReceivedAt > HEARTBEAT_TIMEOUT_MS) {
        ws.close();
      }
    }, 15_000);
  }

  private scheduleReconnect(): void {
    const delay = Math.min(RECONNECT_BASE_MS * 2 ** this.reconnectAttempt, RECONNECT_MAX_MS);
    this.reconnectAttempt += 1;
    this.reconnectTimer = setTimeout(() => this.open(), delay);
  }
}
