import { describe, expect, it } from "vitest";
import { estimateLabelWidth, labelPill } from "@/lib/graph-labels";

describe("图谱标签胶囊几何", () => {
  it("中文按一个字号宽、ASCII 按 0.6 字号宽估宽", () => {
    expect(estimateLabelWidth("记忆", 10)).toBe(20);
    expect(estimateLabelWidth("abcd", 10)).toBe(24);
    expect(estimateLabelWidth("", 11)).toBe(0);
  });

  it("按对齐方式把文字框进胶囊", () => {
    const start = labelPill({
      label: "ab",
      labelX: 100,
      labelY: 50,
      labelAnchor: "start",
    });
    expect(start).toEqual({ x: 95, y: 38, width: estimateLabelWidth("ab") + 10, height: 17 });

    const end = labelPill({
      label: "ab",
      labelX: 100,
      labelY: 50,
      labelAnchor: "end",
    });
    expect(end.x).toBe(100 - estimateLabelWidth("ab") - 5);

    const middle = labelPill({
      label: "ab",
      labelX: 100,
      labelY: 50,
      labelAnchor: "middle",
    });
    expect(middle.x).toBe(100 - (estimateLabelWidth("ab") + 10) / 2);
  });
});
