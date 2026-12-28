/** 圆环图谱的 3D 自由旋转（自研纯函数）：3×3 旋转矩阵 + 正交投影。
 *
 * 圆环布局本身在 z=0 平面上；拖拽时按屏幕轴增量旋转（左右绕 Y、上下绕 X，
 * 左乘累积 → 任意 3D 朝向，无万向锁），再投影回 SVG 画布。标签仍保持水平，
 * 深度决定半径缩放与透明度（近大远小、远处淡一点），圆环辅助线投影成椭圆。
 */

import type { GraphLayout, GraphLayoutNode, LabelAnchor } from "@/lib/memory-graph";

/** 行主序 3×3 矩阵。 */
export type Mat3 = readonly [
  number,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
];

export const IDENTITY_3D: Mat3 = [1, 0, 0, 0, 1, 0, 0, 0, 1];

/** 每拖 1 像素转过的弧度（约 0.43°/px）。 */
export const DRAG_RADIANS_PER_PX = 0.0075;

function multiply(a: Mat3, b: Mat3): Mat3 {
  const out = new Array<number>(9);
  for (let row = 0; row < 3; row += 1) {
    for (let col = 0; col < 3; col += 1) {
      out[row * 3 + col] =
        a[row * 3] * b[col] + a[row * 3 + 1] * b[3 + col] + a[row * 3 + 2] * b[6 + col];
    }
  }
  return out as unknown as Mat3;
}

export function rotationX(angle: number): Mat3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return [1, 0, 0, 0, cos, -sin, 0, sin, cos];
}

export function rotationY(angle: number): Mat3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return [cos, 0, sin, 0, 1, 0, -sin, 0, cos];
}

export function rotationZ(angle: number): Mat3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return [cos, -sin, 0, sin, cos, 0, 0, 0, 1];
}

function apply(m: Mat3, x: number, y: number, z: number): { x: number; y: number; z: number } {
  return {
    x: m[0] * x + m[1] * y + m[2] * z,
    y: m[3] * x + m[4] * y + m[5] * z,
    z: m[6] * x + m[7] * y + m[8] * z,
  };
}

/**
 * 一次拖拽增量：左右 dx 绕屏幕 Y 轴、上下 dy 绕屏幕 X 轴（方向按「抓住球面」的直觉），
 * 新旋转左乘累积（屏幕轴固定，不会万向锁）。
 */
export function applyDragRotation(
  rotation: Mat3,
  dx: number,
  dy: number,
  radiansPerPx = DRAG_RADIANS_PER_PX
): Mat3 {
  if (!dx && !dy) {
    return rotation;
  }
  const next = multiply(rotationX(-dy * radiansPerPx), rotationY(dx * radiansPerPx));
  return multiply(next, rotation);
}

export function isIdentityRotation(rotation: Mat3, epsilon = 1e-3): boolean {
  for (let index = 0; index < 9; index += 1) {
    const expected = index % 4 === 0 ? 1 : 0;
    if (Math.abs(rotation[index] - expected) > epsilon) {
      return false;
    }
  }
  return true;
}

export interface ProjectedNode {
  node: GraphLayoutNode;
  /** 投影后的屏幕坐标（viewBox 坐标系）。 */
  x: number;
  y: number;
  /** 按深度缩放后的节点半径。 */
  r: number;
  /** 旋转后的 z（用来做画家算法排序：远的先画）。 */
  z: number;
  /** 0（最远）.. 1（最近）。 */
  depth: number;
  /** 深度透明度（远的淡一点，但仍可读）。 */
  opacity: number;
  label: string;
  labelX: number;
  labelY: number;
  labelAnchor: LabelAnchor;
}

export interface ProjectedEdge {
  source: string;
  target: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface ProjectedRing {
  layer: string;
  /** 投影后的圆环路径（转成椭圆/直线也成立）。 */
  path: string;
}

export interface ProjectedGraph {
  width: number;
  height: number;
  nodes: ProjectedNode[];
  edges: ProjectedEdge[];
  rings: ProjectedRing[];
}

const RING_SEGMENTS = 72;

/** 把圆环布局按旋转矩阵投影到画布；节点按 z 从远到近排序。纯函数、确定性。 */
export function projectGraph3D(layout: GraphLayout, rotation: Mat3): ProjectedGraph {
  const cx = layout.width / 2;
  const cy = layout.height / 2;
  let baseRadius = 1;
  for (const node of layout.nodes) {
    baseRadius = Math.max(baseRadius, Math.hypot(node.x - cx, node.y - cy));
  }
  for (const ring of layout.rings) {
    baseRadius = Math.max(baseRadius, ring.radius);
  }

  const project = (x: number, y: number) => {
    const rel = apply(rotation, x - cx, y - cy, 0);
    return { x: cx + rel.x, y: cy + rel.y, z: rel.z };
  };

  const nodes: ProjectedNode[] = layout.nodes.map((node) => {
    const point = project(node.x, node.y);
    const depth = Math.max(0, Math.min(1, (point.z / baseRadius + 1) / 2));
    const scale = 0.78 + depth * 0.44;
    const r = node.r * scale;
    const dist = Math.hypot(point.x - cx, point.y - cy);
    let labelX: number;
    let labelY: number;
    let labelAnchor: LabelAnchor;
    if (dist < 1) {
      labelX = point.x;
      labelY = point.y + r + 16;
      labelAnchor = "middle";
    } else {
      const ux = (point.x - cx) / dist;
      const uy = (point.y - cy) / dist;
      labelAnchor = ux > 0.35 ? "start" : ux < -0.35 ? "end" : "middle";
      const gap = r + 10;
      labelX = point.x + ux * gap + (labelAnchor === "start" ? 2 : labelAnchor === "end" ? -2 : 0);
      labelY = point.y + uy * gap + 4;
    }
    return {
      node,
      x: round(point.x),
      y: round(point.y),
      r: round(r),
      z: round(point.z),
      depth,
      opacity: round(0.7 + 0.3 * depth),
      label: node.label,
      labelX: round(labelX),
      labelY: round(labelY),
      labelAnchor,
    };
  });

  const byId = new Map(nodes.map((item) => [item.node.id, item]));
  const edges: ProjectedEdge[] = [];
  for (const edge of layout.edges) {
    const from = byId.get(edge.source);
    const to = byId.get(edge.target);
    if (!from || !to) {
      continue;
    }
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const dist = Math.max(0.5, Math.hypot(dx, dy));
    const ux = dx / dist;
    const uy = dy / dist;
    edges.push({
      source: edge.source,
      target: edge.target,
      x1: round(from.x + ux * from.r),
      y1: round(from.y + uy * from.r),
      x2: round(to.x - ux * to.r),
      y2: round(to.y - uy * to.r),
    });
  }

  const rings: ProjectedRing[] = layout.rings.map((ring) => {
    const parts: string[] = [];
    for (let index = 0; index < RING_SEGMENTS; index += 1) {
      const angle = (2 * Math.PI * index) / RING_SEGMENTS;
      const point = project(cx + ring.radius * Math.cos(angle), cy + ring.radius * Math.sin(angle));
      parts.push(`${index === 0 ? "M" : "L"}${round(point.x)} ${round(point.y)}`);
    }
    return { layer: ring.layer, path: `${parts.join(" ")} Z` };
  });

  // 画家算法：z 越小越远，先画；同深度按 id 定死顺序（确定性）
  nodes.sort((a, b) => a.z - b.z || a.node.id.localeCompare(b.node.id));

  return { width: layout.width, height: layout.height, nodes, edges, rings };
}

function round(value: number): number {
  return Math.round(value * 10) / 10;
}
