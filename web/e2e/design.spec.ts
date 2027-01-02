import { expect, test } from "@playwright/test";
import { alerts, heading, logIn } from "./helpers";

test("a form stays open with its values when sending fails or is cancelled", async ({ page }) => {
  await logIn(page, "asha@acme-a.test");
  await page.getByRole("button", { name: "New project" }).click();
  const create = page.getByRole("dialog", { name: "New project" });
  await create.getByLabel("Name").fill("Dialog test");
  await page.route("**/api/backend/projects", (route) =>
    route.fulfill({ status: 503, json: { detail: "Try again later" } }),
  );
  await create.getByRole("button", { name: "Create project" }).click();
  await expect(create.getByRole("alert")).toContainText("Try again later");
  await expect(create.getByLabel("Name")).toHaveValue("Dialog test");
  await page.unroute("**/api/backend/projects");
  await create.getByRole("button", { name: "Create project" }).click();
  await expect(create).toHaveCount(0);

  await page.getByRole("button", { name: "Upload" }).click();
  const upload = page.getByRole("dialog", { name: "Upload a document" });
  const file = { name: "slow.txt", mimeType: "text/plain", buffer: Buffer.from("slow") };
  await upload.getByLabel("File").setInputFiles(file);
  await page.route("**/documents?name=*", () => {}); // never answers
  await upload.getByRole("button", { name: "Upload" }).click();
  await expect(upload.getByRole("button", { name: "Uploading…" })).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(upload).toBeVisible();
  await upload.getByRole("button", { name: "Cancel" }).click();
  await expect(upload.getByRole("button", { name: "Upload" })).toBeEnabled();
  await expect(upload.getByRole("alert")).toHaveCount(0);
  await expect(upload.getByRole("status")).toContainText("it may already be saved");
  await page.keyboard.press("Escape");
  await expect(upload).toHaveCount(0);
});

test("a table that cannot load says so and does not seem to load forever", async ({ page }) => {
  await page.route("**/api/backend/documents?*", (route) =>
    route.fulfill({ status: 503, json: { detail: "Try again later" } }),
  );
  await logIn(page, "asha@acme-a.test");
  await expect(alerts(page)).toContainText("Try again later");
  await expect(page.getByRole("row")).toHaveCount(1); // only the names of the columns
});

test("admins see when content is logged, or that nobody knows", async ({ page }) => {
  let answer: object = { status: 200, json: { trace_content_mode: "full", is_default: false } };
  await page.route("**/api/backend/settings/tracing", (route) => route.fulfill(answer));
  await logIn(page, "asha@acme-a.test");
  await expect(page.getByText("Content logging: on")).toBeVisible();
  answer = { status: 503, json: { detail: "Try again later" } };
  await page.getByRole("link", { name: "Usage" }).click(); // every page asks again
  await expect(page.getByText("Content logging: unknown")).toBeVisible();
});

test("a phone shows the same pages behind a button", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await logIn(page, "asha@acme-a.test");
  await page.getByRole("button", { name: "Open the menu" }).click();
  await page.getByRole("link", { name: "Usage" }).click();
  await expect(heading(page, "Usage")).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await page.context().clearCookies();
  await logIn(page, "fatima@acme-a.test");
  await page.getByRole("button", { name: "Open the menu" }).click();
  await expect(page.getByRole("navigation").getByRole("link")).toHaveText(["Documents"]);
});

test("replacing a link and deleting a role need a second click", async ({ page }) => {
  await logIn(page, "asha@acme-a.test");
  await heading(page, "Documents").waitFor();
  const dialog = page.getByRole("alertdialog");
  await page.goto("/admin/invites");
  await page.getByRole("button", { name: "Create link" }).click();
  const link = page.getByLabel("Link", { exact: true });
  const first = await link.inputValue();
  await page.getByRole("button", { name: "Replace link" }).click();
  await dialog.getByRole("button", { name: "Replace link" }).click();
  await expect(link).not.toHaveValue(first);
  await page.getByRole("button", { name: "Switch off" }).click();
  await dialog.getByRole("button", { name: "Switch off" }).click();
  await expect(link).toHaveCount(0);

  await page.goto("/admin/roles");
  await page.getByRole("button", { name: "New role" }).click();
  await page.getByLabel("Name").fill("empty");
  await page.getByRole("button", { name: "Save" }).click();
  const role = page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: "empty", exact: true }) });
  await expect(role).toContainText("May do nothing yet.");
  await role.getByRole("button", { name: "Delete" }).click();
  await dialog.getByRole("button", { name: "Delete" }).click();
  await expect(role).toHaveCount(0);
});

test("a copied role holds only what the person may give", async ({ page }) => {
  await page.route("**/api/backend/auth/me", async (route) => {
    const me = (await (await route.fetch()).json()) as { permissions: string[] };
    const permissions = me.permissions.filter((name) => name !== "usage:read");
    await route.fulfill({ json: { ...me, permissions } });
  });
  await logIn(page, "asha@acme-a.test");
  await page.getByRole("link", { name: "People" }).click();
  await page.getByRole("link", { name: "Roles" }).click();
  const admin = page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: "admin", exact: true }) });
  await admin.getByRole("button", { name: "Copy" }).click();
  await expect(page.getByRole("checkbox", { name: /usage:read/ })).not.toBeChecked();
  await expect(page.getByRole("checkbox", { name: /members:read/ })).toBeChecked();
});
