import { describe, expect, it } from "vitest";
import {
  applyDragRotation,
  IDENTITY_3D,
  isIdentityRotation,
  projectGraph3D,
  rotationX,
  rotationY,
  rotationZ,
} from "@/lib/graph-3d";
import { layoutGraph } from "@/lib/memory-graph";
import type { MemoryGraphNode } from "@/types/api";

function node(id: string, layer: "l1" | "l2" | "l3"): MemoryGraphNode {
  return {
    id,
    layer,
    key: "chat",
    kind: "entry",
    text: `条目 ${id}`,
    date: "2026-09-18",
    ref: "",
    stale: false,
    edited: false,
    origin: "consolidator",
    broken: false,
  };
}

const LAYOUT = layoutGraph(
  [node("l3-1", "l3"), node("l2-1", "l2"), node("l2-2", "l2"), node("l1-1", "l1")],
  [{ source: "l3-1", target: "l2-1" }]
);

function spread(points: { x: number; y: number }[], axis: "x" | "y"): number {
  const values = points.map((point) => point[axis]);
  return Math.max(...values) - Math.min(...values);
}

describe("3D 旋转矩阵", () => {
  it("恒等矩阵与单位判定", () => {
    expect(isIdentityRotation(IDENTITY_3D)).toBe(true);
    expect(isIdentityRotation(rotationX(0.3))).toBe(false);
  });

  it("绕 X/Y/Z 各转 360° 回到恒等（浮点容差内）", () => {
    for (const rot of [rotationX(2 * Math.PI), rotationY(2 * Math.PI), rotationZ(2 * Math.PI)]) {
      expect(isIdentityRotation(rot)).toBe(true);
    }
  });

  it("拖动增量左右绕 Y、上下绕 X，并持续积累", () => {
    const one = applyDragRotation(IDENTITY_3D, 100, 0);
    expect(isIdentityRotation(one)).toBe(false);
    expect(one[0]).toBeCloseTo(Math.cos(100 * 0.0075), 5); // 左右拖动只动 Y 轴那一维
    const two = applyDragRotation(one, 0, 100);
    expect(isIdentityRotation(two)).toBe(false);
    // 原地不动返回原矩阵
    expect(applyDragRotation(one, 0, 0)).toBe(one);
  });
});

describe("3D 投影", () => {
  it("恒等旋转下投影位置等于平面布局位置（原样）", () => {
    const projected = projectGraph3D(LAYOUT, IDENTITY_3D);
    for (const item of projected.nodes) {
      const source = LAYOUT.nodes.find((n) => n.id === item.node.id)!;
      expect(item.x).toBeCloseTo(source.x, 0);
      expect(item.y).toBeCloseTo(source.y, 0);
    }
    expect(projected.rings.map((ring) => ring.layer)).toEqual(["l2", "l1"]);
  });

  it("转 90° 后圆环投影压扁成椭圆/直线（x 跨度显著缩小）", () => {
    const ring = layoutGraph(
      [
        node("l3-1", "l3"),
        node("l2-1", "l2"),
        node("l2-2", "l2"),
        node("l2-3", "l2"),
        node("l2-4", "l2"),
      ],
      []
    );
    const flat = projectGraph3D(ring, IDENTITY_3D);
    const tilted = projectGraph3D(ring, rotationY(Math.PI / 2));
    const flatL2 = flat.nodes.filter((item) => item.node.layer === "l2");
    const tiltedL2 = tilted.nodes.filter((item) => item.node.layer === "l2");
    const before = spread(flatL2, "x");
    const after = spread(tiltedL2, "x");
    expect(before).toBeGreaterThan(0);
    expect(after).toBeLessThan(before * 0.2);
    expect(spread(tiltedL2, "y")).toBeCloseTo(spread(flatL2, "y"), 0);
  });

  it("节点按 z 从远到近排序、深度影响半径与透明度，标签坐标有限", () => {
    const projected = projectGraph3D(LAYOUT, rotationX(0.8));
    const zs = projected.nodes.map((item) => item.z);
    expect(zs).toEqual([...zs].sort((a, b) => a - b));
    for (const item of projected.nodes) {
      expect(item.r).toBeGreaterThan(0);
      expect(item.opacity).toBeGreaterThanOrEqual(0.7);
      expect(item.opacity).toBeLessThanOrEqual(1);
      expect(Number.isFinite(item.labelX)).toBe(true);
      expect(Number.isFinite(item.labelY)).toBe(true);
    }
    expect(projected.edges).toHaveLength(1);
    expect(projected.rings[0].path.startsWith("M")).toBe(true);
    expect(projected.rings[0].path.endsWith("Z")).toBe(true);
  });
});
