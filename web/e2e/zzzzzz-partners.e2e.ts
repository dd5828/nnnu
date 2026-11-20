/** P13 伴侣页（§7.11）：建 → 渠道必填拦截 → 改 → IM 会话空态 → 删。
 *
 * 全程零 LLM：只走伴侣 CRUD 与会话列表接口。渠道都保持关闭，不碰飞书/微信/QQ
 * 的真实网络；扫码登录、反向 WS 和 webhook 入站由后端单测覆盖，真机凭证不在这里造。
 */

import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

const NAME = "E2E 学习伴侣";
const RENAMED = "E2E 学习伴侣（改）";

test("伴侣：建、必填拦截、改、看会话、删", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));

  await page.goto("/partners");
  await expect(page.getByRole("heading", { name: "伴侣", exact: true })).toBeVisible();
  await expect(page.getByText("还没有伴侣")).toBeVisible();
  await expect(page.getByTestId("partner-new")).toBeVisible();

  // 建：只填名字和人格，三个渠道都保持关闭
  await page.getByTestId("partner-new").click();
  await expect(page.getByTestId("partner-form")).toBeVisible();
  await page.getByTestId("partner-name").fill(NAME);
  await page.getByTestId("partner-soul").fill("你是 E2E 用的学习伴侣，回答尽量短。");
  await page.getByTestId("partner-save").click();

  const card = page.locator('[data-testid^="partner-card-"]').filter({ hasText: NAME });
  await expect(card).toBeVisible();
  await expect(card).toContainText("默认模型");
  await expect(page.getByTestId("partner-form")).toHaveCount(0);

  const cardTestId = await card.getAttribute("data-testid");
  expect(cardTestId).toBeTruthy();
  const id = (cardTestId ?? "").replace("partner-card-", "");
  expect(id).toMatch(/^pt-/);

  for (const kind of ["feishu", "weixin", "qq"]) {
    await expect(page.getByTestId(`partner-channel-badge-${id}-${kind}`)).toHaveAttribute(
      "data-state",
      "off"
    );
  }

  // 改：先只启用飞书不填密钥，后端必须挡回来；填回名字后保存成功
  await page.getByTestId(`partner-edit-${id}`).click();
  await expect(page.getByTestId("partner-form")).toBeVisible();
  await expect(page.getByTestId("partner-entrypoint-feishu")).toContainText(
    "/channels/feishu/events"
  );
  await expect(page.getByTestId("partner-entrypoint-qq")).toContainText("/channels/qq/ws");
  await page.getByTestId("partner-name").fill(RENAMED);
  await page.getByTestId("partner-channel-enabled-feishu").check();
  await page.getByTestId("partner-save").click();
  await expect(page.getByTestId("partner-error")).toContainText("还差必填项");
  await expect(page.getByTestId("partner-form")).toBeVisible();

  await page.getByTestId("partner-channel-enabled-feishu").uncheck();
  await page.getByTestId("partner-save").click();
  const renamed = page.locator('[data-testid^="partner-card-"]').filter({ hasText: RENAMED });
  await expect(renamed).toBeVisible();
  await expect(page.getByTestId("partner-form")).toHaveCount(0);

  // IM 会话：新伴侣还没有渠道消息，但面板能打开、能拿到空态
  await page.getByTestId(`partner-sessions-toggle-${id}`).click();
  await expect(page.getByTestId(`partner-sessions-${id}`)).toBeVisible();
  await expect(page.getByTestId(`partner-sessions-${id}`)).toContainText("还没收到过消息");

  // 删：确认后卡片消失，回到空态
  await page.getByTestId(`partner-delete-${id}`).click();
  await expect(page.getByTestId("confirm-dialog")).toBeVisible();
  await page.getByTestId("confirm-accept").click();
  await expect(page.locator(`[data-testid="partner-card-${id}"]`)).toHaveCount(0);
  await expect(page.getByText("还没有伴侣")).toBeVisible();

  expect(pageErrors).toEqual([]);
});
