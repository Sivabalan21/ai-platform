import { type Page } from "@playwright/test";

const PASSWORD = "local sample password"; // pragma: allowlist secret

export async function logIn(page: Page, email: string, password = PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
}

export async function logOut(page: Page) {
  await page
    .getByRole("banner")
    .getByRole("button", { name: /\(\w+\)/ })
    .click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
}

// Only ours. Next.js has a hidden alert outside of main, for screen readers.
export const alerts = (page: Page) => page.getByRole("main").getByRole("alert");
export const heading = (page: Page, name: string) => page.getByRole("heading", { name, level: 1 });
