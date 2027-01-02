/** Calls our API from the web server. The browser never talks to the API itself. */

const API_URL = process.env.API_URL ?? "http://localhost:8000";

/** What the browser sends that the API should see. Cookies are ours and stay here. */
const PASSED_ON = ["content-type", "accept"];

/**
 * The API limits logins per address, and would otherwise see only the address of this server.
 *
 * Each proxy adds the address it saw at the end, so only the last one is from a machine we know.
 * The ones before it can be made up by the browser.
 */
export function callerAddress(headers: Headers): string | null {
  return headers.get("x-forwarded-for")?.split(",").at(-1)?.trim() || null;
}

export function apiHeaders(incoming: Headers, accessToken?: string | null): Headers {
  const headers = new Headers();
  for (const name of PASSED_ON) {
    const value = incoming.get(name);
    if (value !== null) headers.set(name, value);
  }
  const address = callerAddress(incoming);
  if (address) headers.set("x-forwarded-for", address);
  if (accessToken) headers.set("authorization", `Bearer ${accessToken}`);
  return headers;
}

export async function callApi(path: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(API_URL + path, { ...init, cache: "no-store", redirect: "manual" });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    console.error("The API cannot be reached:", error instanceof Error ? error.name : "unknown");
    return Response.json(
      { detail: "The service is not available, try again later" },
      { status: 503 },
    );
  }
}
