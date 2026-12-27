/** P13 伴侣页（§7.11）：建 → 渠道必填拦截 → 改 → IM 会话空态 → 删；
 * 再补两条 P13 遗留的界面：按文档裁剪知识库、已删除伴侣的孤儿会话入口。
 *
 * 全程零 LLM：只走伴侣 CRUD、知识库建库与伴侣会话接口。渠道都保持关闭，不碰
 * 飞书/微信/QQ 的真实网络；扫码登录、反向 WS 和 webhook 入站由后端单测覆盖。
 */

import fs from "node:fs";
import path from "node:path";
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

test("伴侣：按文档裁剪知识库 + 已删除伴侣的会话入口", async ({ page, request }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));

  // 建一个带一份文档的知识库（建库 + 上传走 REST，省得点向导）
  const createdKb = await request.post("/api/v1/kbs", { data: { name: "E2E 裁剪库" } });
  expect(createdKb.ok()).toBeTruthy();
  const kbId = (await createdKb.json()).id as string;
  const pdf = path.resolve(__dirname, ".artifacts", "sample.pdf");
  const uploaded = await request.post(`/api/v1/kbs/${kbId}/docs`, {
    multipart: {
      file: {
        name: "sample.pdf",
        mimeType: "application/pdf",
        buffer: fs.readFileSync(pdf),
      },
    },
  });
  expect(uploaded.ok()).toBeTruthy();
  let docId = "";
  await expect
    .poll(
      async () => {
        const manifest = await (await request.get(`/api/v1/kbs/${kbId}`)).json();
        const doc = manifest.docs?.[0];
        if (manifest.status === "ready" && doc?.status === "done") {
          docId = doc.doc_id as string;
          return true;
        }
        return false;
      },
      { timeout: 30000 }
    )
    .toBe(true);

  // 孤儿会话夹具：start-backend.mjs 里 seed 的 pt-deadbeef 飞书会话
  const orphans = (await (await request.get("/api/v1/partners/orphan-sessions")).json())
    .sessions as { id: string }[];
  const orphanId = orphans[0]?.id;
  expect(orphanId).toBeTruthy();

  await page.goto("/partners");
  await expect(page.getByTestId("orphan-sessions")).toBeVisible();
  await expect(page.getByTestId("orphan-sessions")).toContainText("已删除伴侣的会话");
  await expect(page.getByTestId("orphan-sessions")).toContainText("pt-deadbeef");
  await page.getByTestId(`orphan-session-${orphanId}`).click();
  await expect(page.getByTestId("orphan-sessions")).toContainText("在吗");
  await expect(page.getByTestId("orphan-sessions")).toContainText("在，有事你说。");
  await expect(page.getByTestId(`orphan-export-${orphanId}`)).toHaveAttribute(
    "href",
    `/api/v1/sessions/${orphanId}/export`
  );

  // 按文档裁剪：选中知识库 → 勾一篇文档 → 保存 → 刷新后勾选还在
  await page.getByTestId("partner-new").click();
  await page.getByTestId("partner-name").fill("E2E 裁剪伴侣");
  await page.getByTestId(`partner-kb-${kbId}`).check();
  await expect(page.getByTestId(`partner-kb-docs-${kbId}`)).toContainText("整个库");
  await page.getByTestId(`partner-kb-doc-${kbId}-${docId}`).check();
  await expect(page.getByTestId(`partner-kb-docs-${kbId}`)).toContainText("已选 1 篇");
  await page.getByTestId("partner-save").click();

  const card = page.locator('[data-testid^="partner-card-"]').filter({ hasText: "E2E 裁剪伴侣" });
  await expect(card).toBeVisible();
  const partnerId = ((await card.getAttribute("data-testid")) ?? "").replace("partner-card-", "");
  expect(partnerId).toMatch(/^pt-/);

  await page.reload();
  await page.getByTestId(`partner-edit-${partnerId}`).click();
  await expect(page.getByTestId(`partner-kb-docs-${kbId}`)).toContainText("已选 1 篇");
  await expect(page.getByTestId(`partner-kb-doc-${kbId}-${docId}`)).toBeChecked();
  await page.getByTestId("partner-cancel").click();

  // 删孤儿会话：确认后整块消失
  await page.getByTestId(`orphan-session-${orphanId}`).click();
  await page.getByTestId(`orphan-delete-${orphanId}`).click();
  await expect(page.getByTestId("confirm-dialog")).toBeVisible();
  await page.getByTestId("confirm-accept").click();
  await expect(page.getByTestId("orphan-sessions")).toHaveCount(0);

  // 清理这个伴侣
  await page.getByTestId(`partner-delete-${partnerId}`).click();
  await page.getByTestId("confirm-accept").click();
  await expect(page.locator(`[data-testid="partner-card-${partnerId}"]`)).toHaveCount(0);

  expect(pageErrors).toEqual([]);
});
