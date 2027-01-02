/** Requests from our pages. They go to our own web server, which adds the login. */

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail: unknown,
  ) {
    super(message);
  }
}

/** The API sends a text, an object with a message, or a list of invalid fields. */
export function messageOf(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item: { loc?: unknown[]; msg?: string }) => `${String(item.loc?.at(-1))}: ${item.msg}`)
      .join(". ");
  }
  const message = (detail as { message?: unknown } | null | undefined)?.message;
  return typeof message === "string" ? message : "Something went wrong. Please try again";
}

export async function errorFrom(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
  return new ApiError(response.status, messageOf(body?.detail), body?.detail);
}

export function json(method: string, body: unknown): RequestInit {
  return { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) };
}

/** Like fetch, for a path of the API. Raises ApiError unless the answer is a success. */
export async function send(path: string, init?: RequestInit): Promise<Response> {
  const url = `/api/backend${path}`;
  let response = await fetch(url, init);
  // The access token was refused. The server has dropped it, so the next request renews it. Other
  // 401 answers, such as a wrong password for an invite, would only fail again.
  if (response.headers.has("x-login-renewable")) response = await fetch(url, init);
  if (!response.ok) throw await errorFrom(response);
  return response;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await send(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

/** Log in or out. The answer never contains tokens. */
export async function session(action: string, body: object = {}): Promise<void> {
  const response = await fetch(`/api/session/${action}`, json("POST", body));
  if (!response.ok) throw await errorFrom(response);
}
