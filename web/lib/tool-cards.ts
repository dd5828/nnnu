/** 工具卡的展示过滤（纯函数，单测见 tests/tool-cards.test.ts）。
 *
 * 掌握路径的内部工具调用（状态查询、登记题目、判分、建/切路径等）都是流程机械动作，
 * 不该在聊天里摊成一长排折叠卡：判分结果由 MasteryResultCard 接管，提问由 ask_user
 * 卡接管；`ask_user` 的通用工具卡同理隐藏。失败调用（ok === false）仍保留，方便报错。
 */
export function isHiddenToolCard(call: { name: string; ok: boolean | null }): boolean {
  if (call.ok === false) {
    return false;
  }
  return call.name === "ask_user" || call.name.startsWith("mastery_");
}
