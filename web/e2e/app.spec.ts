import { readFile } from "node:fs/promises";
import { expect, type Page, test } from "@playwright/test";
import { OLLAMA_URL } from "../playwright.config";

const PASSWORD = "local sample password"; // pragma: allowlist secret

async function logIn(page: Page, email: string, password = PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
}

// Only ours. Next.js has a hidden alert outside of main, for screen readers.
const alerts = (page: Page) => page.getByRole("main").getByRole("alert");
const heading = (page: Page, name: string) => page.getByRole("heading", { name, level: 1 });

test("wrong password, login, upload, download and logout", async ({ page, context }) => {
  await logIn(page, "asha@acme-a.test", "not the password");
  await expect(page.getByText("Incorrect email or password")).toBeVisible();
  await logIn(page, "asha@acme-a.test");
  await expect(heading(page, "Documents")).toBeVisible();

  // JavaScript can see neither token, in any place where pages usually keep them.
  const visible = await page.evaluate(() =>
    JSON.stringify([document.cookie, { ...localStorage }, { ...sessionStorage }]),
  );
  expect(visible).toBe('["",{},{}]');
  const cookies = await context.cookies();
  expect(cookies.map((cookie) => cookie.name).sort()).toEqual(["access_token", "refresh_token"]);
  expect(cookies.every((cookie) => cookie.httpOnly && cookie.sameSite === "Strict")).toBe(true);

  await page.getByLabel("New project").fill("Browser test");
  await page.getByRole("button", { name: "Create project" }).click();
  const content = Buffer.from("x".repeat(300_000));
  await page
    .getByLabel("File")
    .setInputFiles({ name: "a report.txt", mimeType: "text/plain", buffer: content });
  await page.getByRole("button", { name: "Upload" }).click();
  const row = page.getByRole("row", { name: /a report\.txt/ });
  await expect(row).toContainText("293.0 KB");
  const download = page.waitForEvent("download");
  await row.getByRole("button", { name: "Download" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("a report.txt");
  expect((await readFile(await file.path())).equals(content)).toBe(true);

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(heading(page, "Log in")).toBeVisible();
  await page.goto("/documents");
  await expect(heading(page, "Log in")).toBeVisible();
});

test("the page stays logged in when the access token expires", async ({ page, context }) => {
  await logIn(page, "ben@acme-a.test");
  await expect(heading(page, "Documents")).toBeVisible();
  for (let round = 0; round < 3; round += 1) {
    await context.clearCookies({ name: "access_token" });
    await page.reload(); // sends several requests at once, and all need a new token
    await expect(heading(page, "Documents")).toBeVisible();
    await expect(page.getByLabel("Show documents of")).toBeVisible();
  }
  await expect(alerts(page)).toHaveCount(0);
});

test("somebody in two organizations chooses one", async ({ page }) => {
  await logIn(page, "dana@consultant.test");
  await page.getByRole("button", { name: "Acme B" }).click();
  await expect(page.getByRole("banner")).toContainText("Dana (viewer)");
});

test("text appears while the model is still answering", async ({ page }) => {
  await logIn(page, "asha@acme-a.test");
  await page.getByRole("link", { name: "Playground" }).click();
  await page.getByLabel("Prompt").fill("Hello");
  await page.getByRole("button", { name: "Send" }).click();
  const answer = page.getByTestId("answer");
  await expect(answer).toContainText("word1");
  expect(await answer.textContent()).not.toContain("word9");
  await expect(answer).toContainText("word10 <b>end</b>"); // HTML stays text
  await expect(page.getByText("7 tokens in, 10 out.")).toBeVisible();
  await page.getByRole("link", { name: "Usage" }).click();
  await expect(page.getByRole("row", { name: /llama/ })).toBeVisible();
});

test("Stop ends the work of the model too", async ({ page, request }) => {
  const closed = async () =>
    ((await (await request.get(`${OLLAMA_URL}/closed`)).json()) as { closedEarly: number })
      .closedEarly;
  const before = await closed();
  await logIn(page, "asha@acme-a.test");
  await page.getByRole("link", { name: "Playground" }).click();
  await page.getByLabel("Prompt").fill("Go on forever");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByTestId("answer")).toContainText("word3");
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByText("Stopped.")).toBeVisible();
  await expect.poll(closed).toBe(before + 1);
});

test("an admin sees the budget warning, and a viewer sees no costs", async ({ page }) => {
  await logIn(page, "hana@acme-b.test");
  await expect(page.getByText("The AI budget is almost used up.")).toContainText("$8.50 of $10.00");
  await page.getByRole("link", { name: "Usage" }).click();
  await expect(page.getByText("85% used")).toBeVisible();
  await page.getByRole("button", { name: "Log out" }).click();

  await logIn(page, "mateo@acme-b.test");
  await expect(heading(page, "Documents")).toBeVisible();
  for (const name of ["Usage", "Playground", "People"]) {
    await expect(page.getByRole("link", { name })).toHaveCount(0);
  }
  await expect(page.getByText("The AI budget")).toHaveCount(0);
  await page.goto("/admin/members"); // typing the address does not help
  await expect(alerts(page)).toContainText(/permission|allowed/i);
  await expect(page.getByText("hana@acme-b.test")).toHaveCount(0);
});
