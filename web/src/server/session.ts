/** The login, kept in cookies that JavaScript in the browser cannot read. See ADR 0006. */

import type { NextRequest, NextResponse } from "next/server";
import { apiHeaders, callApi } from "./platform-api";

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
  const response = await callApi("/auth/refresh", {
    method: "POST",
    headers: { ...Object.fromEntries(apiHeaders(headers)), "content-type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  if (response.ok) return (await response.json()) as Tokens;
  return response.status === 401 ? "ended" : "unavailable";
}

function renew(refreshToken: string, headers: Headers): Promise<Renewal> {
  const running = renewals.get(refreshToken);
  if (running) return running;
  const renewal = askForRenewal(refreshToken, headers).catch((): Renewal => "unavailable");
  renewals.set(refreshToken, renewal);
  void renewal.then((result) => {
    // After a failure the next request may try again at once.
    if (result === "unavailable") renewals.delete(refreshToken);
    else setTimeout(() => renewals.delete(refreshToken), REMEMBER_MS).unref();
  });
  return renewal;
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
