/**
 * Refuse changes that another website makes the browser send. It would add our cookies.
 *
 * SameSite=Strict already stops most of this. But another port or subdomain counts as the same
 * site, and here Langfuse runs on another port.
 */
export function isFromOurPages(request: Request): boolean {
  if (request.method === "GET" || request.method === "HEAD") return true;
  const origin = request.headers.get("origin");
  try {
    return origin !== null && new URL(origin).host === request.headers.get("host");
  } catch {
    return false; // "null", from a sandboxed page
  }
}

export function refuseOtherSites(): Response {
  return Response.json({ detail: "This request came from another website" }, { status: 403 });
}
