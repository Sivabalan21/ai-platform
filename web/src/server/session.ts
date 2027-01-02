/** The login, kept in cookies that JavaScript in the browser cannot read. See ADR 0006. */

import type { NextRequest, NextResponse } from "next/server";
import { apiHeaders, callApi, SHORT_CALL_MS } from "./platform-api";

const ACCESS = "access_token";
const REFRESH = "refresh_token";
const REFRESH_SECONDS = 30 * 24 * 60 * 60; // as long as the API accepts a login
const EARLY = 60; // seconds. Renew before the token expires, never during a request.
const REMEMBER_MS = 60_000;

export interface Tokens {
  access_token: string;
  refresh_token: string;
  expires_in: number;
}

export function hasTokens(body: unknown): body is Tokens {
  return typeof body === "object" && body !== null && "access_token" in body;
}

const cookie = {
  httpOnly: true,
  sameSite: "strict",
  secure: process.env.NODE_ENV === "production",
  path: "/",
} as const;

export function saveLogin(response: NextResponse, tokens: Tokens): void {
  const maxAge = Math.max(tokens.expires_in - EARLY, 1);
  response.cookies.set(ACCESS, tokens.access_token, { ...cookie, maxAge });
  response.cookies.set(REFRESH, tokens.refresh_token, { ...cookie, maxAge: REFRESH_SECONDS });
}

export function forgetAccess(response: NextResponse): void {
  response.cookies.set(ACCESS, "", { ...cookie, maxAge: 0 });
}

export function forgetLogin(response: NextResponse): void {
  forgetAccess(response);
  response.cookies.set(REFRESH, "", { ...cookie, maxAge: 0 });
}

export function refreshTokenOf(request: NextRequest): string | null {
  return request.cookies.get(REFRESH)?.value || null;
}

export type Login =
  | { state: "none" }
  | { state: "ready"; accessToken: string; renewed?: Tokens }
  | { state: "ended" } // the API refused the refresh token
  | { state: "unavailable" }; // we could not ask, so keep the cookies

type Renewal = Tokens | "ended" | "unavailable";

/**
 * Each refresh token works once. Using it twice looks like theft, and ends the login everywhere.
 * But a page sends several requests at the same time, and two tabs share the cookies. So requests
 * with the same token share one renewal. Requests that were already on their way when the new
 * cookies arrived still find it here for a minute.
 *
 * This works in one process. Several web servers would have to share this through Redis.
 */
const renewals: Map<string, Promise<Renewal>> = ((
  globalThis as { loginRenewals?: Map<string, Promise<Renewal>> }
).loginRenewals ??= new Map());

async function askForRenewal(refreshToken: string, headers: Headers): Promise<Renewal> {
  const init = {
    method: "POST",
    headers: { ...Object.fromEntries(apiHeaders(headers)), "content-type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  };
  const response = await callApi("/auth/refresh", init, SHORT_CALL_MS);
  if (response.ok) return (await response.json()) as Tokens;
  // 422 means that the cookie holds something that was never a token.
  return response.status === 401 || response.status === 422 ? "ended" : "unavailable";
}

function renew(refreshToken: string, headers: Headers): Promise<Renewal> {
  const running = renewals.get(refreshToken);
  if (running) return running;
  const renewal = askForRenewal(refreshToken, headers).catch((): Renewal => "unavailable");
  renewals.set(refreshToken, renewal);
  void renewal.then((result) => {
    // Remember only what worked. Otherwise made-up cookies could fill the memory.
    if (typeof result === "string") renewals.delete(refreshToken);
    else setTimeout(() => renewals.delete(refreshToken), REMEMBER_MS).unref();
  });
  return renewal;
}

/** Refresh tokens that somebody logged out with a moment ago. */
const loggedOut: Set<string> = ((
  globalThis as { loggedOutTokens?: Set<string> }
).loggedOutTokens ??= new Set());

export function rememberLogout(refreshToken: string): void {
  loggedOut.add(refreshToken);
  setTimeout(() => loggedOut.delete(refreshToken), 5 * REMEMBER_MS).unref();
}

/** The logout did not work, so the login goes on. */
export function forgetLogout(refreshToken: string): void {
  loggedOut.delete(refreshToken);
}

/**
 * Put renewed tokens into the cookies, unless the person logged out while the request was running.
 * Its late answer would log them in again.
 */
export function saveRenewal(request: NextRequest, response: NextResponse, renewed: Tokens): void {
  const before = refreshTokenOf(request);
  if (loggedOut.has(renewed.refresh_token) || (before && loggedOut.has(before))) return;
  saveLogin(response, renewed);
}

export async function readLogin(request: NextRequest): Promise<Login> {
  const accessToken = request.cookies.get(ACCESS)?.value;
  if (accessToken) return { state: "ready", accessToken };
  const refreshToken = refreshTokenOf(request);
  if (!refreshToken) return { state: "none" };
  const result = await renew(refreshToken, request.headers);
  if (result === "ended" || result === "unavailable") return { state: result };
  return { state: "ready", accessToken: result.access_token, renewed: result };
}
