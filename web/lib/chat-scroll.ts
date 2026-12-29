/** 聊天滚动几何（纯函数，只被 MessageList 用，单测见 tests/chat-scroll.test.ts）。
 *
 * 「回复开头对到视口顶部」的物理前提：回合下方得**够滚**。回合内容比一屏短时，
 * 目标 scrollTop 超出了 maxScrollTop，浏览器一夹，回复开头就永远到不了顶。
 * 办法是在列表尾巴垫一块占位（spacer），把空出来的高度补上——见 MessageList
 * 的 writeTailSpacer。
 */

/** 回合开头与视口顶之间留的白（px）：不贴着边，看着不局促 */
export const TURN_TOP_GAP_PX = 8;

/** 让滚动位置把「正文尾部」放到视口顶留白处：答题后新讲解追加在正文尾部，用户正盯着题目区，
 *  不自动滚过去就得自己往上翻。返回新的 scrollTop（不小于 0）。 */
export function scrollTopForContentEnd(
  currentScrollTop: number,
  contentBottom: number,
  gap = TURN_TOP_GAP_PX
): number {
  return Math.max(0, currentScrollTop + contentBottom - gap);
}

/** 让一个元素（ask 卡）完整露进视口所需的最小滚动增量：尽量少滚，不把卡上方的讲解顶走。
 *  元素比可视区还高时退回顶部对齐（先露开头）。 */
export function revealDelta(
  target: { top: number; bottom: number },
  viewport: { top: number; bottom: number },
  margin = 12
): number {
  const innerTop = viewport.top + margin;
  const innerBottom = viewport.bottom - margin;
  if (target.bottom - target.top > innerBottom - innerTop) {
    return target.top - innerTop;
  }
  if (target.bottom > innerBottom) {
    return target.bottom - innerBottom;
  }
  if (target.top < innerTop) {
    return target.top - innerTop;
  }
  return 0;
}

/** 尾巴占位高：让 `scrollTop = 锚点顶 - GAP` 恰好可达（不多滚）。
 *
 * @param viewport 滚动容器可视高（clientHeight）
 * @param contentBelowAnchor 锚点顶以下、**不含占位本身**的内容总高（含底部留白与间距）
 */
export function tailSpacerHeight(viewport: number, contentBelowAnchor: number): number {
  return Math.max(0, viewport - TURN_TOP_GAP_PX - contentBelowAnchor);
}
