import { describe, expect, it } from "vitest";
import {
  TURN_TOP_GAP_PX,
  revealDelta,
  scrollTopForContentEnd,
  tailSpacerHeight,
} from "@/lib/chat-scroll";

describe("尾巴占位高度", () => {
  it("内容比一屏短：补到「回合顶 - 留白」恰好可滚", () => {
    // 视口 800、回合顶以下 200 → 需要 800 - 8 - 200 = 592 的占位
    expect(tailSpacerHeight(800, 200)).toBe(800 - TURN_TOP_GAP_PX - 200);
  });

  it("内容长过一屏：不占位（0）", () => {
    expect(tailSpacerHeight(800, 800)).toBe(0);
    expect(tailSpacerHeight(800, 1200)).toBe(0);
  });

  it("边界：刚好一屏也归零（可达性已由内容本身满足）", () => {
    expect(tailSpacerHeight(800, 800 - TURN_TOP_GAP_PX)).toBe(0);
    expect(tailSpacerHeight(800, 800 - TURN_TOP_GAP_PX - 1)).toBe(1);
  });

  it("不动负值：内容再多也是 0，不产生负高", () => {
    expect(tailSpacerHeight(0, 100)).toBe(0);
  });
});

describe("答题后定位与卡片露出", () => {
  it("正文尾部滚到视口顶部留白处，且不为负", () => {
    // 当前滚在 1000，正文尾部在视口下方 300px → 目标 1000 + 300 - 8
    expect(scrollTopForContentEnd(1000, 300)).toBe(1000 + 300 - TURN_TOP_GAP_PX);
    // 正文尾部跑到视口上方（-300）→ 往上滚回 1000 - 308
    expect(scrollTopForContentEnd(1000, -300)).toBe(1000 - 300 - TURN_TOP_GAP_PX);
    // 滚过头的极端值夹到 0
    expect(scrollTopForContentEnd(10, -500)).toBe(0);
  });

  it("ask 卡没露全时取最小滚动：底边贴视口底、顶边贴视口顶、太高才顶对齐", () => {
    const viewport = { top: 100, bottom: 700 }; // 可视 600，留白 12 → 内区 112–688
    // 卡片完全在内：不动
    expect(revealDelta({ top: 200, bottom: 300 }, viewport)).toBe(0);
    // 卡片在下方，底边超出：只滚超出那截 + 留白
    expect(revealDelta({ top: 650, bottom: 800 }, viewport)).toBe(800 - 688);
    // 卡片在上方，顶边超出：只滚到留白处
    expect(revealDelta({ top: 40, bottom: 140 }, viewport)).toBe(40 - 112);
    // 卡片比可视区还高：顶对齐
    expect(revealDelta({ top: 300, bottom: 1100 }, viewport)).toBe(300 - 112);
  });
});
