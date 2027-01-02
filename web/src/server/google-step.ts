/** A Google login that needs one more step, such as choosing an organization. */

import type { NextRequest, NextResponse } from "next/server";

const COOKIE = "google_step";
const SECONDS = 10 * 60; // as long as the API remembers the ticket

export interface GoogleStep {
  next: string;
  ticket: string;
  organizations?: { id: string; name: string }[];
}

export function readGoogleStep(request: NextRequest): GoogleStep | null {
  try {
    return JSON.parse(request.cookies.get(COOKIE)?.value ?? "null") as GoogleStep | null;
  } catch {
    return null;
  }
}

/** The API answers 409 with the next step. */
export function googleStepIn(body: unknown): GoogleStep | null {
  const detail = (body as { detail?: Partial<GoogleStep> } | null)?.detail;
  if (!detail?.next || !detail.ticket) return null;
  return { next: detail.next, ticket: detail.ticket, organizations: detail.organizations };
}

const options = {
  httpOnly: true,
  sameSite: "strict",
  secure: process.env.NODE_ENV === "production",
  path: "/api/session",
} as const;

export function saveGoogleStep(response: NextResponse, step: GoogleStep): void {
  response.cookies.set(COOKIE, JSON.stringify(step), { ...options, maxAge: SECONDS });
}

export function forgetGoogleStep(response: NextResponse): void {
  response.cookies.set(COOKIE, "", { ...options, maxAge: 0 });
}
