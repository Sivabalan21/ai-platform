import { readFile } from "node:fs/promises";
import { type Page } from "@playwright/test";
import { API_LOG } from "../playwright.config";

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

/** The link in the newest email to this address. Locally, the API writes emails to its log. */
export async function emailedLink(address: string): Promise<string> {
  const emails = (await readFile(API_LOG, "utf8")).split(/^email to /m);
  const newest = emails.findLast((email) => email.startsWith(`${address}: `));
  const link = newest && /^http\S+$/m.exec(newest)?.[0];
  if (!link) throw new Error(`No email with a link was sent to ${address}`);
  return link;
}
