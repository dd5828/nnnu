/** P2 遗留 3：窄屏导航（汉堡菜单 + 侧栏/会话列表抽屉）+ 抽屉开着时的焦点圈闭。
 *
 * 离屏判定必须用 toBeInViewport()：抽屉是 translate 移出去的，元素照样有尺寸、
 * Playwright 的 toBeVisible() 会判它「可见」（宽高非零），只有视口相交才分得出开没开。
 */

import { expect, test } from "@playwright/test";

// 与 useFocusTrap 里那份保持一致：桌面端「Tab 能走出去」用它取侧栏最后一个可聚焦元素
const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

test.use({ viewport: { width: 390, height: 844 } }); // iPhone 14 竖屏

test("⑰ 窄屏：侧栏与会话列表都是抽屉，汉堡开、点导航/遮罩/Esc 关，开时焦点圈在抽屉里", async ({
  page,
}) => {
  await page.goto("/");

  const sidebar = page.getByTestId("app-sidebar");
  const navMenu = page.getByTestId("nav-menu");
  /** 焦点现在是不是在某个 testid 容器里（圈闭断言用）。 */
  const focusedIn = (testid: string) =>
    page.evaluate(
      (id) => document.activeElement?.closest(`[data-testid="${id}"]`) !== null,
      testid
    );

  await expect(sidebar).not.toBeInViewport(); // 默认收着
  await expect(navMenu).toBeVisible(); // 汉堡只在窄屏露头

  // 汉堡开 → 点导航项：既跳转又自动收起
  await navMenu.click();
  await expect(sidebar).toBeInViewport();
  await page.getByRole("link", { name: "知识中心" }).click();
  await expect(page).toHaveURL(/\/knowledge$/);
  await expect(sidebar).not.toBeInViewport();

  // 遮罩点空白也能关（抽屉宽 208px，点 x=380 落在遮罩上）
  await navMenu.click();
  await expect(sidebar).toBeInViewport();
  await page.getByTestId("nav-overlay").click({ position: { x: 380, y: 800 } });
  await expect(sidebar).not.toBeInViewport();

  // 开着时是一层「对话框」：焦点搬进抽屉，Tab/Shift+Tab 绕多少圈都出不去
  await navMenu.click();
  await expect(sidebar).toBeInViewport();
  await expect(navMenu).toHaveAttribute("aria-expanded", "true");
  await expect(navMenu).toHaveAttribute("aria-controls", "app-sidebar");
  await expect(sidebar).toHaveAttribute("role", "dialog");
  await expect.poll(() => focusedIn("app-sidebar")).toBe(true);
  for (let i = 0; i < 30; i += 1) {
    await page.keyboard.press("Tab");
  }
  expect(await focusedIn("app-sidebar")).toBe(true);
  for (let i = 0; i < 6; i += 1) {
    await page.keyboard.press("Shift+Tab");
  }
  expect(await focusedIn("app-sidebar")).toBe(true);

  // Esc 关：顺手把焦点还给打开它的汉堡
  await page.keyboard.press("Escape");
  await expect(sidebar).not.toBeInViewport();
  await expect(navMenu).toHaveAttribute("aria-expanded", "false");
  await expect(navMenu).toBeFocused();

  // 桌面端回归：侧栏常驻，圈闭与对话框语义都要摘掉，Tab 一步就能走出去
  await navMenu.click();
  await expect(sidebar).toBeInViewport();
  await page.setViewportSize({ width: 1024, height: 800 });
  await expect(navMenu).toBeHidden(); // 汉堡只属于窄屏
  await expect(sidebar).toBeInViewport();
  await expect(sidebar).not.toHaveAttribute("role", "dialog");
  await sidebar.locator(FOCUSABLE).last().focus();
  await page.keyboard.press("Tab");
  expect(await focusedIn("app-sidebar")).toBe(false);
  await page.setViewportSize({ width: 390, height: 844 }); // 复位，回窄屏

  // 聊天会话列表并入全局侧栏抽屉：原聊天页单独的会话列/抽屉不再存在
  await page.goto("/");
  await expect(page.getByTestId("chat-sessions")).toHaveCount(0);
  await expect(page.getByTestId("chat-sessions-toggle")).toHaveCount(0);
  await navMenu.click();
  await expect(sidebar).toBeInViewport();
  const sessions = page.getByTestId("sidebar-sessions");
  await expect(sessions).toBeInViewport();
  await expect(sessions.getByText("解释傅里叶变换", { exact: false }).first()).toBeVisible();
});

// ㉔ 窄屏：会话进度条整条不渲染——内容列右边没有一点槽位。先断「会话里有多个提问」，
// 再断「进度条没有」——跟 ㉓（宽屏有）组成对照，才是对槽位门的有效断言。
test("㉔ 窄屏：同一个会话有多个提问，进度条也不出现（槽位不够）", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-menu").click();
  await page
    .getByTestId("sidebar-sessions")
    .getByText("解释傅里叶变换", { exact: false })
    .first()
    .click();
  await expect(page.locator("textarea").first()).toBeVisible({ timeout: 15000 });

  const bubbles = page.getByTestId("user-message");
  await expect(bubbles.first()).toBeVisible({ timeout: 15000 });
  expect(await bubbles.count()).toBeGreaterThanOrEqual(2); // 该显示却没显示，才是门在起作用
  await expect(page.getByTestId("question-rail")).toHaveCount(0);
});

// ㉖ 桌面端：左侧导航可折叠成图标栏（默认展开），折叠状态刷新后还记得
test("㉖ 桌面端侧栏折叠：默认展开，可收起成图标栏，刷新后保持", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  const sidebar = page.getByTestId("app-sidebar");
  const toggle = page.getByTestId("sidebar-collapse-toggle");
  const width = async () => (await sidebar.boundingBox())?.width ?? 0;

  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-label", "收起侧栏");
  await expect.poll(width).toBeGreaterThan(200);

  // 收起：窄成图标栏，导航项只剩图标（靠 aria-label/title 还能认），会话列表藏起来
  await toggle.click();
  await expect.poll(width).toBeLessThan(80);
  await expect(toggle).toHaveAttribute("aria-label", "展开侧栏");
  await expect(page.getByRole("link", { name: "知识中心" })).toBeVisible();
  await expect(page.getByTestId("sidebar-sessions")).toBeHidden();

  // 刷新后记住折叠状态
  await page.reload();
  await expect(toggle).toHaveAttribute("aria-label", "展开侧栏");
  await expect.poll(width).toBeLessThan(80);

  // 再展开恢复原样
  await toggle.click();
  await expect.poll(width).toBeGreaterThan(200);
  await expect(toggle).toHaveAttribute("aria-label", "收起侧栏");
  await expect(page.getByTestId("sidebar-sessions")).toBeVisible();
});
