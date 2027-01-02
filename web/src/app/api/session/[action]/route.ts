/** Starts and ends logins. The API answers with tokens, and we keep them in cookies. */

import { type NextRequest, NextResponse } from "next/server";
import {
  forgetGoogleStep,
  googleStepIn,
  readGoogleStep,
  saveGoogleStep,
} from "@/server/google-step";
import { apiHeaders, callApi, SHORT_CALL_MS } from "@/server/platform-api";
import { isFromOurPages, refuseOtherSites } from "@/server/same-origin";
import {
  forgetLogin,
  forgetLogout,
  hasTokens,
  refreshTokenOf,
  rememberLogout,
  saveLogin,
} from "@/server/session";

/** Our name for each way to log in, and the API route behind it. */
const LOGINS: Record<string, string> = {
  login: "/auth/login",
  "google-choose-organization": "/auth/google/choose-organization",
  "google-link": "/auth/google/link",
  "google-accept-invite": "/auth/google/accept-invite",
};

type Context = RouteContext<"/api/session/[action]">;

const notFound = () => NextResponse.json({ detail: "Not found" }, { status: 404 });

/** What the page after a Google login has to ask. The ticket itself stays in the cookie. */
export async function GET(request: NextRequest, context: Context): Promise<Response> {
  if ((await context.params).action !== "google-step") return notFound();
  const step = readGoogleStep(request);
  if (!step) return NextResponse.json({ detail: "Please start again" }, { status: 404 });
  return NextResponse.json(
    { next: step.next, organizations: step.organizations ?? [] },
    { headers: { "cache-control": "no-store" } },
  );
}

export async function POST(request: NextRequest, context: Context): Promise<Response> {
  if (!isFromOurPages(request)) return refuseOtherSites();
  const { action } = await context.params;
  if (action === "logout") return logOut(request);
  const path = Object.hasOwn(LOGINS, action) ? LOGINS[action] : undefined;
  return path ? logIn(request, path, action.startsWith("google-")) : notFound();
}

async function logIn(request: NextRequest, path: string, withGoogle: boolean): Promise<Response> {
  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ detail: "Send JSON" }, { status: 400 });
  }
  const step = withGoogle ? readGoogleStep(request) : null;
  if (withGoogle) {
    if (!step) {
      return NextResponse.json({ detail: "Please log in with Google again" }, { status: 401 });
    }
    body = { ...body, ticket: step.ticket };
  }
  const headers = apiHeaders(request.headers);
  headers.set("content-type", "application/json");
  const answer = await callApi(
    path,
    { method: "POST", headers, body: JSON.stringify(body) },
    SHORT_CALL_MS,
  );
  const result: unknown = await answer.json().catch(() => null);

  if (answer.ok && hasTokens(result)) {
    const response = new NextResponse(null, { status: 204 });
    saveLogin(response, result);
    forgetGoogleStep(response);
    return response;
  }
  const retryAfter = answer.headers.get("retry-after");
  const options = {
    status: answer.ok ? 502 : answer.status,
    headers: { "cache-control": "no-store", ...(retryAfter && { "retry-after": retryAfter }) },
  };
  const next = withGoogle ? googleStepIn(result) : null;
  if (next) {
    const visible = { next: next.next, organizations: next.organizations ?? [] };
    const response = NextResponse.json({ detail: visible }, options);
    saveGoogleStep(response, next);
    return response;
  }
  return NextResponse.json(result ?? { detail: "Something went wrong" }, options);
}

async function logOut(request: NextRequest): Promise<Response> {
  const refreshToken = refreshTokenOf(request);
  if (refreshToken) {
    const headers = apiHeaders(request.headers);
    headers.set("content-type", "application/json");
    const body = JSON.stringify({ refresh_token: refreshToken });
    rememberLogout(refreshToken);
    const answer = await callApi("/auth/logout", { method: "POST", headers, body }, SHORT_CALL_MS);
    // Say so, or somebody on a shared computer would believe that the login is over.
    if (!answer.ok) {
      forgetLogout(refreshToken);
      return NextResponse.json({ detail: "Logging out did not work, try again" }, { status: 503 });
    }
  }
  const response = new NextResponse(null, { status: 204 });
  forgetLogin(response);
  return response;
}
