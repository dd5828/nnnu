import { describe, expect, it } from "vitest";
import { useChatStore, type ActiveTurn, type UiMessage } from "@/hooks/useChat";

const oldMessage: UiMessage = {
  id: "m1",
  role: "user",
  content: "旧会话里的消息",
  thinking: null,
  tool_calls: [],
  citations: [],
  cost: null,
  created_at: 1,
  metadata: {},
};

const oldTurn: ActiveTurn = {
  turnId: "t1",
  sessionId: "sess-old",
  model: null,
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

describe("回到首页", () => {
  it("goHome 清掉当前会话视图，回到空态首页", () => {
    useChatStore.setState({
      sessionId: "sess-old",
      messages: [oldMessage],
      active: oldTurn,
      topError: "旧错误",
      kbIds: ["kb1"],
      modelRef: "deepseek:deepseek-chat",
      agentConnection: "ag-1",
      persona: "teacher",
      personaDescription: null,
    });
    useChatStore.getState().goHome();
    const state = useChatStore.getState();
    expect(state.sessionId).toBeNull();
    expect(state.messages).toEqual([]);
    expect(state.active).toBeNull();
    expect(state.topError).toBeNull();
    expect(state.kbIds).toEqual([]);
    expect(state.modelRef).toBeNull();
    expect(state.agentConnection).toBeNull();
    // 问答风格和「能力」一样是输入区的一档模式：回首页不重置用户选好的风格
    expect(state.persona).toBe("teacher");
    useChatStore.setState({ persona: null });
  });
});
