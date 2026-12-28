/** 学情分析的纯展示计算：错因文案键、条形宽度、正确率百分比。 */

/** 错因键 → 题库已有文案键（questions.cause_<key>），两页共用一份翻译。 */
export function causeLabelKey(cause: string): string {
  return `questions.cause_${cause}`;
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
