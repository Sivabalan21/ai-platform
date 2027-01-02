import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { heading, logIn } from "./helpers";

const PAGES = [
  "documents",
  "usage",
  "playground",
  "admin/members",
  "admin/roles",
  "admin/invites",
  "admin/requests",
];

/** Finds what a program can find, such as weak contrast or fields without a name. */
async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const found = violations.map(({ id, nodes }) => [id, ...nodes.map((node) => node.html)]);
  expect(found, page.url()).toEqual([]);
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`pages meet WCAG AA in ${colorScheme} mode`, async ({ browser }) => {
    test.slow(); // one test scans many pages
    const page = await (
      await browser.newContext({ colorScheme, reducedMotion: "reduce" })
    ).newPage();
    const problems: string[] = [];
    page.on("console", (message) => {
      if (message.type() === "error") problems.push(message.text());
    });
    for (const path of [
      "login",
      "signup",
      "join#token",
      "invite#token",
      "signup/confirm#token",
      "join/confirm#token",
    ]) {
      await page.goto(`/${path}`);
      await expectAccessible(page);
    }
    await logIn(page, "hana@acme-b.test");
    await heading(page, "Documents").waitFor();
    for (const path of PAGES) {
      await page.goto(`/${path}`);
      await page.waitForLoadState("networkidle"); // tables are filled by then
      await expectAccessible(page);
    }
    await page.goto("/documents");
    await page.getByRole("button", { name: "Upload" }).click();
    await page.getByRole("dialog").waitFor();
    await expectAccessible(page);
    await page.goto("/admin/members");
    await page.getByRole("button", { name: "Remove" }).first().click();
    await page.getByRole("alertdialog").waitFor();
    await expectAccessible(page);
    await page.getByRole("alertdialog").getByRole("button", { name: "Remove" }).hover();
    await expectAccessible(page); // colours change under the mouse
    await page.goto("/documents");
    await page.getByRole("button", { name: "Hana (admin)" }).click();
    await page.getByRole("menu").waitFor();
    await expectAccessible(page);
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto("/documents");
    await page.waitForLoadState("networkidle");
    await expectAccessible(page);
    await page.getByRole("button", { name: "Open the menu" }).click();
    await page.getByRole("dialog").waitFor();
    await expectAccessible(page);
    expect(problems).toEqual([]);
  });
}

test("light or dark is a choice that stays", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator("html")).toHaveClass(/light/);
  await page.getByRole("button", { name: "Switch between light and dark" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/dark/);
});
