import { describe, expect, it } from "vitest";
import { isHiddenToolCard } from "@/lib/tool-cards";

describe("工具卡展示过滤", () => {
  it("掌握路径内部工具与 ask_user 的通用卡隐藏", () => {
    expect(isHiddenToolCard({ name: "mastery_status", ok: true })).toBe(true);
    expect(isHiddenToolCard({ name: "mastery_quiz", ok: null })).toBe(true);
    expect(isHiddenToolCard({ name: "mastery_grade", ok: true })).toBe(true);
    expect(isHiddenToolCard({ name: "ask_user", ok: true })).toBe(true);
  });

  it("失败调用、其他工具与判分结果卡之外的调用照常显示", () => {
    expect(isHiddenToolCard({ name: "mastery_grade", ok: false })).toBe(false);
    expect(isHiddenToolCard({ name: "rag", ok: true })).toBe(false);
    expect(isHiddenToolCard({ name: "web_search", ok: null })).toBe(false);
  });
});
