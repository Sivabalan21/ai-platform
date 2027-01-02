import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { OLLAMA_URL } from "../playwright.config";
import { alerts, emailedLink, heading, logIn, logOut } from "./helpers";

const NEW_PASSWORD = "a brand new password"; // pragma: allowlist secret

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

  await page.getByRole("button", { name: "New project" }).click();
  const create = page.getByRole("dialog", { name: "New project" });
  await create.getByLabel("Name").fill("Browser test");
  await create.getByRole("button", { name: "Create project" }).click();
  await expect(create).toHaveCount(0);
  await expect(page.getByLabel("Show documents of").locator("option:checked")).toHaveText(
    "Browser test",
  );
  const content = Buffer.from("x".repeat(300_000));
  await page.getByRole("button", { name: "Upload" }).click();
  const upload = page.getByRole("dialog", { name: "Upload a document" });
  await expect(upload.getByLabel("Project").locator("option:checked")).toHaveText("Browser test");
  await upload
    .getByLabel("File")
    .setInputFiles({ name: "a report.txt", mimeType: "text/plain", buffer: content });
  await upload.getByRole("button", { name: "Upload" }).click();
  await expect(upload).toHaveCount(0);
  const row = page.getByRole("row", { name: /a report\.txt/ });
  await expect(row).toContainText("293.0 KB");
  const download = page.waitForEvent("download");
  await row.getByRole("button", { name: "Download" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("a report.txt");
  expect((await readFile(await file.path())).equals(content)).toBe(true);

  await logOut(page);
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
  await expect(page.getByText("Content logging: off")).toBeVisible();
  await page.getByRole("link", { name: "Usage" }).click();
  await expect(page.getByText("85% used")).toBeVisible();
  await logOut(page);

  await logIn(page, "mateo@acme-b.test");
  await expect(heading(page, "Documents")).toBeVisible();
  for (const name of ["Usage", "Playground", "People"]) {
    await expect(page.getByRole("link", { name })).toHaveCount(0);
  }
  await expect(page.getByText("The AI budget")).toHaveCount(0);
  await expect(page.getByText("Content logging")).toHaveCount(0);
  await page.goto("/usage"); // typing the address does not help
  await expect(alerts(page)).toContainText(/permission|allowed/i);
  await expect(page.getByText("$8.50")).toHaveCount(0);
});

test("signup creates an organization only after the email is confirmed", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Organization").fill("Browser Company");
  await page.getByLabel("Your name").fill("Rosa");
  await page.getByLabel("Email").fill("rosa@example.com");
  await page.getByLabel("Password").fill(NEW_PASSWORD);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText("We sent a link to rosa@example.com")).toBeVisible();
  await logIn(page, "rosa@example.com", NEW_PASSWORD);
  await expect(page.getByText("Incorrect email or password")).toBeVisible();

  await page.goto(await emailedLink("rosa@example.com"));
  await page.getByLabel("Password").fill("not what was chosen");
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(alerts(page)).toContainText("not the password you chose");
  await page.getByLabel("Password").fill(NEW_PASSWORD);
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByText("Your account is ready")).toBeVisible();
  await logIn(page, "rosa@example.com", NEW_PASSWORD);
  await expect(page.getByRole("banner")).toContainText("Rosa (admin)");
});

test("an admin manages roles, invites, join requests and members", async ({ page, browser }) => {
  await logIn(page, "hana@acme-b.test");
  await page.getByRole("link", { name: "People" }).click();

  await page.getByRole("link", { name: "Roles" }).click();
  await page.getByRole("button", { name: "New role" }).click();
  await page.getByLabel("Name").fill("auditor");
  await page.getByRole("checkbox", { name: /usage:read/ }).check();
  await page.getByRole("button", { name: "Save" }).click();
  const auditor = page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: "auditor", exact: true }) });
  await expect(auditor).toContainText("usage:read");
  await auditor.getByRole("button", { name: "Edit" }).click();
  await page.getByRole("checkbox", { name: /members:read/ }).check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(auditor.getByRole("listitem")).toHaveText(["members:read", "usage:read"]);
  const builtIn = page.locator("section", { hasText: "viewerbuilt in" });
  await expect(builtIn.getByRole("button", { name: "Copy" })).toBeVisible();
  await expect(builtIn.getByRole("button", { name: "Edit" })).toHaveCount(0);

  await page.getByRole("link", { name: "Invites" }).click();
  await page.getByLabel("Email").fill("nora@example.com");
  await page.getByLabel("Role").selectOption("auditor");
  await page.getByRole("button", { name: "Invite", exact: true }).click();
  await expect(page.getByRole("row", { name: /nora@example\.com/ })).toContainText("auditor");
  await expect(page.getByText("We sent an invite to nora@example.com")).toBeVisible();
  await page.getByRole("button", { name: "Create link" }).click();
  const joinLink = await page.getByLabel("Link").inputValue();

  const visitor = await (await browser.newContext()).newPage();
  await visitor.goto(await emailedLink("nora@example.com"));
  await visitor.getByLabel("Name").fill("Nora");
  await visitor.getByLabel("Password").fill(NEW_PASSWORD);
  await visitor.getByRole("button", { name: "Join" }).click();
  await expect(visitor.getByText("Your account is ready")).toBeVisible();
  await logIn(visitor, "nora@example.com", NEW_PASSWORD);
  await expect(visitor.getByRole("banner")).toContainText("Nora (auditor)");
  await logOut(visitor);
  await expect(heading(visitor, "Log in")).toBeVisible();

  for (const name of ["Olaf", "Petra"]) {
    await visitor.goto("/login");
    await visitor.goto(joinLink);
    await visitor.getByLabel("Name").fill(name);
    await visitor.getByLabel("Email").fill(`${name.toLowerCase()}@example.com`);
    await visitor.getByLabel("Password").fill(NEW_PASSWORD);
    await visitor.getByRole("button", { name: "Ask to join" }).click();
    await expect(visitor.getByText("You asked to join Acme B")).toBeVisible();
  }
  await page.getByRole("link", { name: "Join requests" }).click();
  const olafsRequest = page.getByRole("row", { name: /Olaf/ });
  await expect(olafsRequest).toContainText("Not confirmed yet");
  await expect(olafsRequest.getByRole("button", { name: "Approve" })).toBeDisabled();
  await visitor.goto("/login");
  await visitor.goto(await emailedLink("olaf@example.com"));
  await visitor.getByLabel("Password").fill(NEW_PASSWORD);
  await visitor.getByRole("button", { name: "Confirm" }).click();
  await expect(visitor.getByText("once somebody at Acme B approves")).toBeVisible();
  await visitor.goto("/login");
  await page.reload();
  await page.getByRole("row", { name: /Olaf/ }).getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("row", { name: /Olaf/ })).toHaveCount(0);
  await page.getByRole("row", { name: /Petra/ }).getByRole("button", { name: "Reject" }).click();
  await expect(page.getByText("Nobody is waiting")).toBeVisible();
  await logIn(visitor, "olaf@example.com", NEW_PASSWORD);
  await expect(visitor.getByRole("banner")).toContainText("Olaf (viewer)");

  await page.getByRole("link", { name: "Members" }).click();
  const olaf = page.getByRole("row", { name: /olaf@example\.com/ });
  await olaf.getByLabel("Role of Olaf").selectOption("engineer");
  await visitor.reload();
  await expect(visitor.getByRole("banner")).toContainText("Olaf (engineer)");
  await olaf.getByRole("button", { name: "Remove" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Remove Olaf?" });
  await dialog.getByRole("button", { name: "Keep it" }).click();
  await expect(olaf).toHaveCount(1);
  await olaf.getByRole("button", { name: "Remove" }).click();
  await dialog.getByRole("button", { name: "Remove" }).click();
  await expect(olaf).toHaveCount(0);
  await expect(page.getByRole("main")).toBeFocused(); // not lost with the button
  await visitor.reload();
  await expect(heading(visitor, "Log in")).toBeVisible();
  // Nobody can change their own role here, and so lock themselves out.
  await expect(page.getByRole("row", { name: /hana@/ }).getByRole("button")).toHaveCount(0);
});
