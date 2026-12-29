import { describe, expect, it } from "vitest";
import { useChatStore } from "@/hooks/useChat";
import {
  CUSTOM_PERSONA,
  DEFAULT_PERSONA,
  PERSONA_OPTIONS,
  normalizePersona,
  personaLabelKey,
} from "@/lib/personas";

describe("问答风格纯函数", () => {
  it("默认风格是实践导师，选项包含默认/实践导师/老师/同伴/研究助理", () => {
    expect(DEFAULT_PERSONA).toBe("application_mentor");
    expect(PERSONA_OPTIONS.map((option) => option.value)).toEqual([
      null,
      "application_mentor",
      "teacher",
      "peer",
      "research_assistant",
    ]);
  });

  it("存储值归一：合法预设与 custom 保留，脏值回落默认 null", () => {
    expect(normalizePersona("application_mentor")).toBe("application_mentor");
    expect(normalizePersona("teacher")).toBe("teacher");
    expect(normalizePersona(CUSTOM_PERSONA)).toBe(CUSTOM_PERSONA);
    expect(normalizePersona(null)).toBeNull();
    expect(normalizePersona(undefined)).toBeNull();
    expect(normalizePersona("")).toBeNull();
    expect(normalizePersona("pirate")).toBeNull();
    expect(normalizePersona(42)).toBeNull();
  });

  it("风格值映射到 locale 文案键", () => {
    expect(personaLabelKey(null)).toBe("chat.personaDefault");
    expect(personaLabelKey("application_mentor")).toBe("chat.personaApplicationMentor");
    expect(personaLabelKey("teacher")).toBe("chat.personaTeacher");
    expect(personaLabelKey("peer")).toBe("chat.personaPeer");
    expect(personaLabelKey("research_assistant")).toBe("chat.personaResearchAssistant");
    expect(personaLabelKey(CUSTOM_PERSONA)).toBe("chat.personaCustom");
  });

  it("store 的 setPersona 归一预设与自定义描述，空描述回落默认", () => {
    const before = useChatStore.getState();
    try {
      useChatStore.getState().setPersona(CUSTOM_PERSONA, "  先结论再推导  ");
      expect(useChatStore.getState().persona).toBe(CUSTOM_PERSONA);
      expect(useChatStore.getState().personaDescription).toBe("先结论再推导");

      useChatStore.getState().setPersona("teacher");
      expect(useChatStore.getState().persona).toBe("teacher");
      expect(useChatStore.getState().personaDescription).toBeNull();

      useChatStore.getState().setPersona("pirate");
      expect(useChatStore.getState().persona).toBeNull();

      useChatStore.getState().setPersona(CUSTOM_PERSONA, "   ");
      expect(useChatStore.getState().persona).toBeNull();
      expect(useChatStore.getState().personaDescription).toBeNull();
    } finally {
      useChatStore.setState({
        persona: before.persona,
        personaDescription: before.personaDescription,
      });
    }
  });
});
