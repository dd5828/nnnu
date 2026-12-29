/** 学情分析的纯展示计算：错因/题型/难度文案键、条形宽度、正确率百分比。 */

/** 错因键 → 题库已有文案键（questions.cause_<key>），两页共用一份翻译。 */
export function causeLabelKey(cause: string): string {
  return `questions.cause_${cause}`;
}

/** 路径模式 → 学习页已有文案键（learning.mode_<mode>），未知值兜底 learn。 */
export function pathModeKey(mode: string): string {
  return mode === "consolidate" ? "learning.mode_consolidate" : "learning.mode_learn";
}

/** 题型键 → 题库已有文案键；未知值原样返回（不硬套单选）。 */
export function questionTypeLabelKey(type: string): string {
  return type === "single" || type === "multi" || type === "short"
    ? `questions.type_${type}`
    : type;
}

/** 难度键 → 题库已有文案键；未知值原样返回。 */
export function difficultyLabelKey(difficulty: string): string {
  return difficulty === "easy" ||
    difficulty === "medium" ||
    difficulty === "hard" ||
    difficulty === "mixed"
    ? `questions.difficulty_${difficulty}`
    : difficulty;
}

/** 条形宽度百分比（相对最大值）：0–100 的整数，坏数据不画出鬼条。 */
export function barPercent(count: number, max: number): number {
  if (!Number.isFinite(count) || !Number.isFinite(max) || max <= 0 || count <= 0) {
    return 0;
  }
  return Math.min(100, Math.round((count / max) * 100));
}

/** 0–1 的比例 → 0–100 百分比整数（越界夹住）。 */
export function ratePercent(rate: number): number {
  if (!Number.isFinite(rate)) {
    return 0;
  }
  return Math.round(Math.min(1, Math.max(0, rate)) * 100);
}
