/** Passes requests of our pages on to the API, with the access token from the cookie. */

import { type NextRequest, NextResponse } from "next/server";
import { apiHeaders, callApi } from "@/server/platform-api";
import { isFromOurPages, refuseOtherSites } from "@/server/same-origin";
import { forgetAccess, forgetLogin, readLogin, saveRenewal } from "@/server/session";

/**
 * Only what the pages need. Login routes are missing on purpose: they answer with tokens, which
 * JavaScript must never see. /api/session handles those.
 */
const ALLOWED = [
  /^auth\/(me|signup|confirm-signup|accept-invite|join-requests|confirm-join)$/,
  /^(projects|documents|members|permissions|roles|invites|join-link|join-requests)(\/|$)/,
  /^gateway\/(models|test)$/,
  /^usage$/,
  /^settings\/tracing$/,
];
const PASSED_BACK = ["content-type", "retry-after", "x-accel-buffering"];

async function handle(
  request: NextRequest,
  context: RouteContext<"/api/backend/[...path]">,
): Promise<Response> {
  if (!isFromOurPages(request)) return refuseOtherSites();
  const { path } = await context.params;
  const target = path.map(encodeURIComponent).join("/");
  // A part such as ".." would lead to a path that was not checked.
  if (path.some((part) => part === "." || part === "..") || !ALLOWED.some((a) => a.test(target))) {
    return NextResponse.json({ detail: "Not found" }, { status: 404 });
  }

  const login = await readLogin(request);
  if (login.state === "unavailable") {
    return NextResponse.json(
      { detail: "The service is not available, try again later" },
      { status: 503 },
    );
  }
  const answer = await callApi(`/${target}${request.nextUrl.search}`, {
    method: request.method,
    headers: apiHeaders(request.headers, login.state === "ready" ? login.accessToken : null),
    // Both bodies are streams. An upload never fills our memory, and the text of a model arrives
    // word by word.
    body: request.body,
    signal: request.signal, // when the browser leaves, the API stops too
    duplex: "half",
  } as RequestInit);

  const headers = new Headers({ "cache-control": "no-store" });
  for (const name of PASSED_BACK) {
    const value = answer.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const response = new NextResponse(answer.body, { status: answer.status, headers });
  if (login.state === "ready" && login.renewed) saveRenewal(request, response, login.renewed);
  if (login.state === "ended") forgetLogin(response);
  // The access token is no longer good. The next request gets a new one, or ends the login. Other
  // 401 answers, such as a wrong password for an invite, do not have this header.
  else if (
    answer.status === 401 &&
    answer.headers.has("www-authenticate") &&
    login.state === "ready" &&
    !login.renewed
  ) {
    forgetAccess(response);
    response.headers.set("x-login-renewable", "true"); // tells the page to ask again
  }
  return response;
}

export { handle as DELETE, handle as GET, handle as PATCH, handle as POST, handle as PUT };
