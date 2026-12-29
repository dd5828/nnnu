/** 问答风格（persona，§7.1）：与后端 capabilities/chat/personas.py 同一张预设表。
 *
 * 预设行为文本在 prompts/{zh,en}/chat.yaml（双语，后端按输出语言解析），会话级粘性；
 * 界面显示名与说明归 locales（chat.persona* 键）。这里只做值归一与文案键映射。
 */

export const CUSTOM_PERSONA = "custom";
/** 新会话默认风格：实践导师（每个概念都联系真实应用举例）。 */
export const DEFAULT_PERSONA = "application_mentor";

export interface PersonaOption {
  value: string | null;
  labelKey: string;
  hintKey: string;
}

export const PERSONA_OPTIONS: readonly PersonaOption[] = [
  { value: null, labelKey: "chat.personaDefault", hintKey: "chat.personaDefaultHint" },
  {
    value: "application_mentor",
    labelKey: "chat.personaApplicationMentor",
    hintKey: "chat.personaApplicationMentorHint",
  },
  { value: "teacher", labelKey: "chat.personaTeacher", hintKey: "chat.personaTeacherHint" },
  { value: "peer", labelKey: "chat.personaPeer", hintKey: "chat.personaPeerHint" },
  {
    value: "research_assistant",
    labelKey: "chat.personaResearchAssistant",
    hintKey: "chat.personaResearchAssistantHint",
  },
];

const PRESET_IDS = new Set<string>(
  PERSONA_OPTIONS.map((option) => option.value).filter((value): value is string => value !== null)
);

/** 存储值归一：只认预设 id 与 custom，其余（含旧脏值）一律回落 null（默认）。 */
export function normalizePersona(value: unknown): string | null {
  if (typeof value !== "string" || !value) {
    return null;
  }
  if (value === CUSTOM_PERSONA || PRESET_IDS.has(value)) {
    return value;
  }
  return null;
}

/** 当前风格 → 按钮/选项显示的文案键。 */
export function personaLabelKey(persona: string | null): string {
  if (persona === CUSTOM_PERSONA) {
    return "chat.personaCustom";
  }
  const found = PERSONA_OPTIONS.find((option) => option.value === persona);
  return found ? found.labelKey : "chat.personaDefault";
}
