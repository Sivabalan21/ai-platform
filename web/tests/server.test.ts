import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { GET as backendGet, POST as backendPost } from "@/app/api/backend/[...path]/route";
import { GET as sessionGet, POST as sessionPost } from "@/app/api/session/[action]/route";
import { GET as googleGet } from "@/app/auth/google/[step]/route";
import { callerAddress } from "@/server/platform-api";

const api = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
const TOKENS = { access_token: "new-access", refresh_token: "new-refresh", expires_in: 900 };

beforeEach(() => {
  vi.stubGlobal("fetch", api);
  vi.stubEnv("TRUST_PROXY", "true");
});
afterEach(() => {
  api.mockReset();
  vi.unstubAllEnvs();
});

function request(path: string, init: { method?: string; cookie?: string; origin?: string } = {}) {
  const headers = new Headers({ host: "app.test", "x-forwarded-for": "6.6.6.6, 203.0.113.9" });
  if (init.cookie) headers.set("cookie", init.cookie);
  if (init.method === "POST") headers.set("origin", init.origin ?? "http://app.test");
  const body = init.method === "POST" ? "{}" : undefined;
  return new NextRequest(`http://app.test${path}`, { method: init.method, headers, body });
}

const backend = (path: string, init = {}) => {
  const context = { params: Promise.resolve({ path: path.split("?")[0]!.split("/") }) };
  const handler = (init as { method?: string }).method === "POST" ? backendPost : backendGet;
  return handler(request(`/api/backend/${path}`, init), context);
};
const session = (action: string, init: object = { method: "POST" }) =>
  sessionPost(request(`/api/session/${action}`, init), { params: Promise.resolve({ action }) });
const google = (step: string, init = {}) =>
  googleGet(request(`/auth/google/${step}?code=x`, init), { params: Promise.resolve({ step }) });

const sentHeaders = (call = 0) => new Headers(api.mock.calls[call]![1].headers);
const cookies = (response: Response) => response.headers.getSetCookie().join("\n");

test("login keeps the tokens out of the answer", async () => {
  api.mockResolvedValue(Response.json(TOKENS));
  const response = await session("login");
  expect(response.status).toBe(204);
  expect(await response.text()).toBe("");
  expect(cookies(response)).toMatch(/refresh_token=new-refresh;.*HttpOnly;.*SameSite=strict/i);
});

test("the access token goes to the API, and our cookies do not", async () => {
  api.mockResolvedValue(Response.json([]));
  await backend("documents?limit=5", { cookie: "access_token=abc; refresh_token=secret" });
  expect(api.mock.calls[0]![0]).toBe("http://localhost:8000/documents?limit=5");
  expect(sentHeaders().get("authorization")).toBe("Bearer abc");
  expect(sentHeaders().get("cookie")).toBeNull();
});

test("requests at the same time share one renewal", async () => {
  let refreshes = 0;
  api.mockImplementation(async (url) => {
    if (!url.endsWith("/auth/refresh")) return Response.json([]);
    refreshes += 1;
    await new Promise((resolve) => setTimeout(resolve, 10));
    return Response.json(TOKENS);
  });
  const cookie = "refresh_token=shared";
  const responses = await Promise.all([1, 2, 3].map(() => backend("documents", { cookie })));
  responses.push(await backend("projects", { cookie })); // was on its way with the old cookie
  expect(refreshes).toBe(1);
  for (const response of responses) {
    expect(response.status).toBe(200);
    expect(cookies(response)).toContain("refresh_token=new-refresh");
  }
});

test("a refused renewal ends the login, but an outage does not", async () => {
  api.mockResolvedValueOnce(Response.json({}, { status: 401 }));
  api.mockResolvedValueOnce(Response.json({ detail: "Not authenticated" }, { status: 401 }));
  const ended = await backend("documents", { cookie: "refresh_token=refused" });
  expect(ended.status).toBe(401);
  expect(cookies(ended)).toMatch(/refresh_token=;/);

  vi.spyOn(console, "error").mockImplementation(() => undefined);
  api.mockRejectedValueOnce(new TypeError("fetch failed"));
  const outage = await backend("documents", { cookie: "refresh_token=good" });
  expect(outage.status).toBe(503);
  expect(cookies(outage)).toBe("");

  api.mockResolvedValueOnce(Response.json(TOKENS)).mockResolvedValueOnce(Response.json([]));
  expect((await backend("documents", { cookie: "refresh_token=good" })).status).toBe(200);
});

test.each([
  "auth/login",
  "auth/refresh",
  "auth/google/link",
  "documents/../auth/login",
  "settings",
  "docs",
])("%s cannot be reached through the backend route", async (path) => {
  expect((await backend(path)).status).toBe(404);
  expect(api).not.toHaveBeenCalled();
});

test("other websites cannot change anything", async () => {
  for (const origin of ["http://evil.test", "http://app.test:3000", "null"]) {
    const init = { method: "POST", origin, cookie: "access_token=abc" };
    expect((await backend("projects", init)).status).toBe(403);
    expect((await session("logout", init)).status).toBe(403);
  }
  expect(api).not.toHaveBeenCalled();
});

test("the API sees the address that our proxy saw, not one the browser made up", () => {
  expect(callerAddress(new Headers({ "x-forwarded-for": "6.6.6.6, 203.0.113.9" }))).toBe(
    "203.0.113.9",
  );
  expect(callerAddress(new Headers())).toBeNull();
  vi.stubEnv("TRUST_PROXY", "");
  expect(callerAddress(new Headers({ "x-forwarded-for": "6.6.6.6" }))).toBeNull();
});

test("every kind of request passes the address on", async () => {
  api.mockImplementation(async () => Response.json(TOKENS));
  await session("login");
  await backend("documents", { cookie: "refresh_token=address" }); // a renewal, then the request
  await google("callback");
  expect(api).toHaveBeenCalledTimes(4);
  for (let call = 0; call < 4; call += 1) {
    expect(sentHeaders(call).get("x-forwarded-for")).toBe("203.0.113.9");
  }
});

test("a late answer does not undo a logout", async () => {
  let answer: (response: Response) => void = () => undefined;
  api.mockImplementation((url) => {
    if (url.endsWith("/auth/refresh")) return Promise.resolve(Response.json(TOKENS));
    if (url.endsWith("/auth/logout")) return Promise.resolve(new Response(null, { status: 204 }));
    return new Promise((resolve) => (answer = resolve));
  });
  const cookie = "refresh_token=leaving";
  const slow = backend("documents", { cookie });
  await vi.waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  await session("logout", { method: "POST", cookie });
  answer(Response.json([]));
  expect(cookies(await slow)).toBe("");
});

test("only a refused access token asks the page to try again", async () => {
  const headers = { "www-authenticate": "Bearer" };
  api.mockResolvedValueOnce(Response.json({ detail: "no" }, { status: 401, headers }));
  const expired = await backend("documents", { cookie: "access_token=old" });
  expect(expired.headers.has("x-login-renewable")).toBe(true);
  api.mockResolvedValueOnce(Response.json({ detail: "Wrong password" }, { status: 401 }));
  const init = { method: "POST", cookie: "access_token=good" }; // logged in to another company
  const wrongPassword = await backend("auth/accept-invite", init);
  expect(wrongPassword.headers.has("x-login-renewable")).toBe(false);
  expect(cookies(wrongPassword)).toBe("");
});

test("a cookie that was never a token is removed", async () => {
  api.mockImplementation(async () => Response.json({}, { status: 422 }));
  expect(cookies(await backend("usage", { cookie: "refresh_token=nonsense" }))).toMatch(
    /refresh_token=;/,
  );
});

test("logging out needs the API, because the login lives there", async () => {
  const init = { method: "POST", cookie: "refresh_token=abc" };
  api.mockResolvedValueOnce(Response.json({}, { status: 500 }));
  const failed = await session("logout", init);
  expect([failed.status, cookies(failed)]).toEqual([503, ""]);
  // The person keeps working, so a renewal must still be saved.
  api.mockResolvedValueOnce(Response.json(TOKENS)).mockResolvedValueOnce(Response.json([]));
  expect(cookies(await backend("documents", { cookie: init.cookie }))).toContain("new-refresh");

  api.mockResolvedValueOnce(new Response(null, { status: 204 }));
  expect(cookies(await session("logout", init))).toMatch(/refresh_token=;/);
});

test("the limit for logins reaches the page", async () => {
  const headers = { "retry-after": "7" };
  api.mockResolvedValue(Response.json({ detail: "Too many" }, { status: 429, headers }));
  const response = await session("login");
  expect([response.status, response.headers.get("retry-after")]).toEqual([429, "7"]);
});

test("a Google login that needs another step hides its ticket", async () => {
  const organizations = [{ id: "1", name: "Acme" }];
  const detail = { next: "choose_organization", ticket: "secret-ticket", organizations };
  const headers = { "set-cookie": "google_login=x; Path=/auth/google; HttpOnly" };
  api.mockResolvedValueOnce(Response.json({ detail }, { status: 409, headers }));
  const back = await google("callback", { cookie: "google_login=abc; access_token=mine" });
  expect([back.status, back.headers.get("location")]).toEqual([303, "/login/google"]);
  expect(sentHeaders().get("cookie")).toBe("google_login=abc");
  expect(cookies(back)).toContain("google_login=x");

  const step = /google_step=[^;]+/.exec(cookies(back))![0];
  const shown = await sessionGet(request("/api/session/google-step", { cookie: step }), {
    params: Promise.resolve({ action: "google-step" }),
  });
  expect(await shown.json()).toEqual({ next: "choose_organization", organizations });

  api.mockResolvedValueOnce(Response.json(TOKENS));
  const done = await session("google-choose-organization", { method: "POST", cookie: step });
  expect(JSON.parse(api.mock.calls[1]![1].body as string)).toEqual({ ticket: "secret-ticket" });
  expect(cookies(done)).toContain("access_token=new-access");
});

test("a failed Google login returns to the login page with a code only", async () => {
  api.mockResolvedValue(Response.json({ detail: "text" }, { status: 400 }));
  expect((await google("callback")).headers.get("location")).toBe("/login?google=400");
});
