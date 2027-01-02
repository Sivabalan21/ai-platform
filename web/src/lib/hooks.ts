"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api } from "./api";

function textOf(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong";
}

interface Result<T> {
  path: string;
  data?: T;
  error?: string;
  status?: number;
}

/** Load a path of the API. Without a path, nothing happens yet. */
export function useData<T>(path: string | null) {
  const [version, setVersion] = useState(0);
  const [result, setResult] = useState<Result<T> | null>(null);
  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    const show = (next: Result<T>) => {
      if (!controller.signal.aborted) setResult(next);
    };
    api<T>(path, { signal: controller.signal }).then(
      (data) => show({ path, data }),
      (error: unknown) =>
        show({ path, error: textOf(error), status: (error as { status?: number }).status }),
    );
    return () => controller.abort();
  }, [path, version]);
  // While a new path loads, do not show the data of the old one.
  const current = result?.path === path ? result : null;
  const reload = useCallback(() => setVersion((old) => old + 1), []);
  return { data: current?.data, error: current?.error, status: current?.status, reload };
}

/** Run something after a click: one at a time, and with its error. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const running = useRef(false); // at once, while "busy" waits for the next render
  const run = useCallback(async (action: () => Promise<void>) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError(textOf(caught));
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, []);
  const clearError = useCallback(() => setError(null), []);
  return { busy, error, run, clearError };
}

function onHashChange(listener: () => void) {
  window.addEventListener("hashchange", listener);
  return () => window.removeEventListener("hashchange", listener);
}

/** The part of the address after #. Browsers never send it, so secrets in links stay out of logs. */
export function useHash(): string {
  return useSyncExternalStore(
    onHashChange,
    () => window.location.hash.slice(1),
    () => "",
  );
}
