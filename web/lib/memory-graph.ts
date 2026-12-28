/** 记忆图谱布局（§7.10 验收②）：三层同心圆环布局（自研，确定性纯函数）。
 *
 * 为什么用圆环而不是力导向：记忆本身就是分层的——L3 画像在中心、L2 事实在
 * 中环、L1 事件在外环，圆环把「层级」直接画出来，比一团力导向点阵直观；
 * 圆环位置只由节点层与输入顺序决定，同一输入永远同一输出（单测钉死）。
 *
 * 渲染约定（dataviz 规则）：边 2px、节点直径 ≥16px、节点带 2px surface 描边；
 * 颜色只表达「层」，文字一律墨色 token，色觉障碍读者靠标签与图例辨认。
 */

import type { MemoryGraphEdge, MemoryGraphNode } from "@/types/api";

export type LabelAnchor = "start" | "middle" | "end";

export interface GraphLayoutNode extends MemoryGraphNode {
  x: number;
  y: number;
  r: number;
  label: string;
  /** 标签胶囊的锚点位置与对齐方式（渲染层据此画底框，不自己算角度）。 */
  labelX: number;
  labelY: number;
  labelAnchor: LabelAnchor;
}

export interface GraphLayoutEdge {
  source: string;
  target: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface GraphRing {
  layer: string;
  radius: number;
}

export interface GraphLayout {
  width: number;
  height: number;
  nodes: GraphLayoutNode[];
  edges: GraphLayoutEdge[];
  /** 同心圆环辅助线：L2 中环 / L1 外环（没有节点就没有对应环）。 */
  rings: GraphRing[];
}

/** 节点半径按层递减：L3 画像最大 → L2 事实 → L1 原始行；断链结点同 L2。 */
export function nodeRadius(node: Pick<MemoryGraphNode, "layer" | "broken">): number {
  if (node.broken) {
    return 11;
  }
  if (node.layer === "l3") {
    return 16;
  }
  if (node.layer === "l2") {
    return 12;
  }
  return 9;
}

/** 标签截断（图谱节点标题；悬停 tooltip 给全文）。 */
export function truncateLabel(text: string, limit = 18): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > limit ? `${flat.slice(0, limit)}…` : flat;
}

interface Options {
  width?: number;
  height?: number;
  iterations?: number;
  labelLimit?: number;
}

interface Point {
  x: number;
  y: number;
}

/** 把一个节点按角度摆在圆环上（radius=0 时就在圆心）。 */
function ringPoint(cx: number, cy: number, radius: number, angle: number): Point {
  return { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) };
}

/** 标签放在节点外侧的径向方向；上/下/左/右分别给不同对齐，尽量不压别的节点。 */
function labelPlacement(
  cx: number,
  cy: number,
  x: number,
  y: number,
  r: number
): { labelX: number; labelY: number; labelAnchor: LabelAnchor } {
  const dx = x - cx;
  const dy = y - cy;
  const dist = Math.hypot(dx, dy);
  if (dist < 1) {
    // 圆心节点（单独一个 L3 / 单个实体）：标签放正下方
    return { labelX: x, labelY: y + r + 18, labelAnchor: "middle" };
  }
  const ux = dx / dist;
  const uy = dy / dist;
  const gap = r + 10;
  const anchor: LabelAnchor = ux > 0.35 ? "start" : ux < -0.35 ? "end" : "middle";
  return {
    labelX: x + ux * gap + (anchor === "start" ? 2 : anchor === "end" ? -2 : 0),
    labelY: y + uy * gap + 4,
    labelAnchor: anchor,
  };
}

/**
 * 计算布局：同一输入 + 同一参数 → 同一输出。
 *
 * - L3 在中心（多个时围成小内环）；
 * - L2 均分在中环；L1 均分在外环（展开 L3/L2 之后才出现）；
 * - 有外环时中环自动收小，外环封在画布内；
 * - 边只连两端都存在的节点，端点停在节点圆周上；越界坐标夹回画布。
 */
export function layoutGraph(
  nodes: MemoryGraphNode[],
  edges: MemoryGraphEdge[],
  options: Options = {}
): GraphLayout {
  const width = options.width ?? 840;
  const height = options.height ?? 560;
  const labelLimit = options.labelLimit ?? 18;
  const cx = width / 2;
  const cy = height / 2;

  const l3: number[] = [];
  const l2: number[] = [];
  const l1: number[] = [];
  nodes.forEach((node, index) => {
    if (node.layer === "l3") {
      l3.push(index);
    } else if (node.layer === "l2") {
      l2.push(index);
    } else {
      l1.push(index);
    }
  });

  const points: Point[] = nodes.map(() => ({ x: cx, y: cy }));
  const rings: GraphRing[] = [];
  // 可用最大半径：给外侧标签留出上下边距（画布高 560 时 ≈240）
  const maxRadius = Math.min(width / 2 - 80, height / 2 - 40);

  // L3：单个在圆心；多个围成小内环（从正上方起顺时针）
  if (l3.length > 0) {
    const radius = l3.length === 1 ? 0 : Math.min(52, 24 + l3.length * 10);
    l3.forEach((index, order) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * order) / l3.length;
      points[index] = ringPoint(cx, cy, radius, angle);
    });
  }

  // 中环（L2）：有 L1 外环时收小，给外环腾空间；只有一个且没有更内层时放圆心
  const hasL1 = l1.length > 0;
  const hasL3 = l3.length > 0;
  let l2Radius = 0;
  if (l2.length > 0) {
    const centered = l2.length === 1 && !hasL3;
    if (centered) {
      l2Radius = 0;
    } else {
      const base = hasL1
        ? Math.max(110, Math.min(155, 60 + l2.length * 9))
        : Math.max(125, Math.min(215, 50 + l2.length * 12));
      l2Radius = Math.min(base, hasL1 ? maxRadius - 82 : maxRadius);
      l2.forEach((index, order) => {
        const angle = -Math.PI / 2 + (2 * Math.PI * order) / l2.length;
        points[index] = ringPoint(cx, cy, l2Radius, angle);
      });
    }
    if (l2Radius > 0) {
      rings.push({ layer: "l2", radius: l2Radius });
    }
  }

  // 外环（L1）：只在中环外面摆；没有 L2 时直接从外圈起
  let l1Radius = 0;
  if (hasL1) {
    const base = Math.max(l2Radius + 86, 175 + Math.min(40, l1.length * 4));
    l1Radius = Math.min(base, maxRadius);
    l1.forEach((index, order) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * order) / l1.length;
      points[index] = ringPoint(cx, cy, l1Radius, angle);
    });
    rings.push({ layer: "l1", radius: l1Radius });
  }

  const layoutNodes: GraphLayoutNode[] = nodes.map((node, index) => {
    const point = points[index];
    const r = nodeRadius(node);
    const placement = labelPlacement(cx, cy, point.x, point.y, r);
    return {
      ...node,
      x: round(point.x),
      y: round(point.y),
      r,
      label: truncateLabel(node.text || node.id, labelLimit),
      labelX: round(placement.labelX),
      labelY: round(placement.labelY),
      labelAnchor: placement.labelAnchor,
    };
  });

  const byId = new Map<string, number>();
  nodes.forEach((node, index) => byId.set(node.id, index));
  const layoutEdges: GraphLayoutEdge[] = [];
  for (const edge of edges) {
    const a = byId.get(edge.source);
    const b = byId.get(edge.target);
    if (a === undefined || b === undefined || a === b) {
      continue;
    }
    const from = points[a];
    const to = points[b];
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const dist = Math.max(0.5, Math.hypot(dx, dy));
    const ux = dx / dist;
    const uy = dy / dist;
    layoutEdges.push({
      source: nodes[a].id,
      target: nodes[b].id,
      x1: round(from.x + ux * nodeRadius(nodes[a])),
      y1: round(from.y + uy * nodeRadius(nodes[a])),
      x2: round(to.x - ux * nodeRadius(nodes[b])),
      y2: round(to.y - uy * nodeRadius(nodes[b])),
    });
  }

  return { width, height, nodes: layoutNodes, edges: layoutEdges, rings };
}

function round(value: number): number {
  return Math.round(value * 10) / 10;
}
