"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect } from "react";
import { session } from "@/lib/api";
import { day, usd } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import type { Me, Usage } from "@/lib/types";
import { Button, ErrorNotice, Notice } from "./ui";

const MeContext = createContext<Me | null>(null);

export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe works only inside Shell");
  return me;
}

/** Hides what would not work. This is only for comfort: the API checks every request itself. */
export function useCan(permission: string): boolean {
  return useMe().permissions.includes(permission);
}

const PAGES = [
  { href: "/documents", name: "Documents", needs: "documents:read" },
  { href: "/usage", name: "Usage", needs: "usage:read" },
  { href: "/playground", name: "Playground", needs: "gateway:test" },
  { href: "/admin/members", name: "People", needs: "members:read" },
];

/** The frame of all pages after login. */
export function Shell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const path = usePathname();
  const { data: me, error, status } = useData<Me>("/auth/me");
  const logout = useAction();

  useEffect(() => {
    if (status === 401) router.replace("/login");
  }, [status, router]);

  if (!me) {
    return (
      <main className="mx-auto max-w-md p-16">
        {error && status !== 401 ? <ErrorNotice text={error} /> : <p>Loading…</p>}
      </main>
    );
  }
  return (
    <MeContext value={me}>
      <header className="border-b border-stone-200 bg-white dark:border-stone-800 dark:bg-stone-900">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 text-sm">
          <span className="font-semibold">{me.organization_name}</span>
          <nav className="flex flex-wrap gap-4">
            {PAGES.filter((page) => me.permissions.includes(page.needs)).map((page) => (
              <Link
                key={page.href}
                href={page.href}
                aria-current={path.split("/")[1] === page.href.split("/")[1] ? "page" : undefined}
                className="py-1 text-stone-500 hover:text-stone-900 aria-[current]:font-medium aria-[current]:text-teal-700 dark:hover:text-stone-100 dark:aria-[current]:text-teal-400"
              >
                {page.name}
              </Link>
            ))}
          </nav>
          <span className="ml-auto text-stone-500">
            {me.name} ({me.role})
          </span>
          <Button
            look="plain"
            disabled={logout.busy}
            onClick={() =>
              logout.run(async () => {
                await session("logout");
                router.replace("/login");
              })
            }
          >
            Log out
          </Button>
        </div>
      </header>
      <main className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <ErrorNotice text={logout.error} />
        {me.permissions.includes("usage:read") && <BudgetNotice key={path} />}
        {children}
      </main>
    </MeContext>
  );
}

function BudgetNotice() {
  const { data: usage } = useData<Usage>("/usage");
  if (!usage || usage.status === "ok") return null;
  if (Number(usage.budget_usd) === 0) {
    return <Notice>Paid AI models are not switched on for your organization yet.</Notice>;
  }
  const blocked = usage.status === "blocked";
  return (
    <Notice look={blocked ? "error" : "warning"}>
      {blocked ? "The AI budget for this month is used up. " : "The AI budget is almost used up. "}
      {usd(usage.spent_usd)} of {usd(usage.budget_usd)} spent.{" "}
      {blocked && "Paid models are blocked. "}
      It starts again on {day(usage.resets_at)}.
    </Notice>
  );
}
