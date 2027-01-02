/**
 * Logging in with Google: /auth/google/login sends the browser there, and Google sends it back to
 * /auth/google/callback. Both pass through to the API, which does the protocol.
 *
 * The API sets a cookie that ties the login to this browser. Its path is /auth/google, so these
 * pages must have the same path.
 */

import { type NextRequest, NextResponse } from "next/server";
import { googleStepIn, saveGoogleStep } from "@/server/google-step";
import { apiHeaders, callApi, SHORT_CALL_MS } from "@/server/platform-api";
import { hasTokens, saveLogin } from "@/server/session";

const API_COOKIE = "google_login";

export async function GET(
  request: NextRequest,
  context: RouteContext<"/auth/google/[step]">,
): Promise<Response> {
  const { step } = await context.params;
  if (step !== "login" && step !== "callback") return new NextResponse(null, { status: 404 });

  const headers = apiHeaders(request.headers);
  const cookie = request.cookies.get(API_COOKIE);
  if (cookie) headers.set("cookie", `${API_COOKIE}=${cookie.value}`);
  const answer = await callApi(
    `/auth/google/${step}${request.nextUrl.search}`,
    { headers },
    SHORT_CALL_MS,
  );

  const toPage = (path: string) =>
    // Relative, because behind a proxy this server does not know its own public address.
    new NextResponse(null, { status: 303, headers: { location: path } });
  let response: NextResponse;
  const location = answer.headers.get("location");
  if (step === "login" && answer.status === 302 && location) {
    response = new NextResponse(null, { status: 302, headers: { location } });
  } else {
    const body: unknown = await answer.json().catch(() => null);
    const next = googleStepIn(body);
    if (answer.ok && hasTokens(body)) {
      response = toPage("/documents");
      saveLogin(response, body);
    } else if (next) {
      response = toPage("/login/google");
      saveGoogleStep(response, next);
    } else {
      // A code and not a text. Otherwise a link could show any message on our login page.
      response = toPage(`/login?google=${answer.status}`);
    }
  }
  for (const value of answer.headers.getSetCookie()) response.headers.append("set-cookie", value);
  response.headers.set("cache-control", "no-store");
  return response;
}
