import { describe, expect, it } from "vitest";
import { barPercent, causeLabelKey, ratePercent } from "@/lib/analytics";

describe("学情分析展示纯函数", () => {
  it("错因键映射到题库共用文案键", () => {
    expect(causeLabelKey("concept_unclear")).toBe("questions.cause_concept_unclear");
    expect(causeLabelKey("memory_weak")).toBe("questions.cause_memory_weak");
  });

  it("条形宽度按最大值折算并夹在 0–100", () => {
    expect(barPercent(2, 4)).toBe(50);
    expect(barPercent(4, 4)).toBe(100);
    expect(barPercent(1, 3)).toBe(33);
    expect(barPercent(5, 4)).toBe(100);
    expect(barPercent(0, 4)).toBe(0);
    expect(barPercent(3, 0)).toBe(0);
    expect(barPercent(Number.NaN, 4)).toBe(0);
  });

  it("正确率 0–1 转百分比整数并夹住", () => {
    expect(ratePercent(0.333)).toBe(33);
    expect(ratePercent(1)).toBe(100);
    expect(ratePercent(0)).toBe(0);
    expect(ratePercent(-0.5)).toBe(0);
    expect(ratePercent(2)).toBe(100);
    expect(ratePercent(Number.NaN)).toBe(0);
  });
});
