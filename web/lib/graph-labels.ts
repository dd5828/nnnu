/** 图谱标签胶囊的纯几何：估算文字宽度 + 按对齐方式算底框。 */

import type { LabelAnchor } from "@/lib/memory-graph";

export interface LabelPill {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** 粗略估宽：CJK 按一个字号宽，ASCII 按 0.6 个字号宽（只给底框尺寸，不追求像素级）。 */
export function estimateLabelWidth(label: string, fontSize = 11): number {
  let width = 0;
  for (const char of Array.from(label)) {
    width += char.codePointAt(0)! > 0xff ? fontSize : fontSize * 0.6;
  }
  return Math.ceil(width);
}

export interface LabelGeometry {
  labelX: number;
  labelY: number;
  labelAnchor: LabelAnchor;
  label: string;
}

/** 标签锚点 → 胶囊底框（text 基线在 labelY，胶囊上下各留一点内边距）。 */
export function labelPill(
  geometry: LabelGeometry,
  {
    fontSize = 11,
    padX = 5,
    height = 17,
  }: { fontSize?: number; padX?: number; height?: number } = {}
): LabelPill {
  const textWidth = estimateLabelWidth(geometry.label, fontSize);
  const width = textWidth + padX * 2;
  let x: number;
  if (geometry.labelAnchor === "start") {
    x = geometry.labelX - padX;
  } else if (geometry.labelAnchor === "end") {
    x = geometry.labelX - textWidth - padX;
  } else {
    x = geometry.labelX - width / 2;
  }
  return { x, y: geometry.labelY - fontSize - 1, width, height };
}
