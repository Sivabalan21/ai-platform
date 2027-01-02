"use client";

import { ChevronDownIcon, EyeIcon, EyeOffIcon, LogOutIcon } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect } from "react";
import { session } from "@/lib/api";
import { day, usd } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import type { Me, TraceMode, Usage } from "@/lib/types";
import { ErrorNotice, Notice } from "./blocks";
import { MobileMenu, Sidebar } from "./navigation";
import { ThemeToggle } from "./theme-toggle";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "./ui/dropdown-menu";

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
      <main className="mx-auto max-w-md p-16 text-sm text-muted-foreground">
        {error && status !== 401 ? <ErrorNotice text={error} /> : <p>Loading…</p>}
      </main>
    );
  }
  const logOut = () =>
    logout.run(async () => {
      await session("logout");
      router.replace("/login");
    });
  return (
    <MeContext value={me}>
      <a
        href="#content"
        className="sr-only z-50 rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to the content
      </a>
      <div className="flex min-h-svh">
        <Sidebar permissions={me.permissions} />
        <div className="min-w-0 flex-1">
          <header className="sticky top-0 z-10 flex h-14 items-center gap-2 border-b bg-background px-4">
            <MobileMenu permissions={me.permissions} />
            <span className="truncate text-sm font-medium">{me.organization_name}</span>
            <div className="ml-auto flex items-center gap-2">
              {me.permissions.includes("settings:manage") && <ContentLogging path={path} />}
              <ThemeToggle />
              <UserMenu me={me} busy={logout.busy} onLogOut={logOut} />
            </div>
          </header>
          <main
            id="content"
            tabIndex={-1}
            className="mx-auto max-w-6xl scroll-mt-14 space-y-6 p-4 outline-none md:p-8"
          >
            <ErrorNotice text={logout.error} />
            {me.permissions.includes("usage:read") && <BudgetNotice key={path} />}
            {children}
          </main>
        </div>
      </div>
    </MeContext>
  );
}

function UserMenu({ me, busy, onLogOut }: { me: Me; busy: boolean; onLogOut: () => void }) {
  return (
    // Not modal: a small menu should not hide the page from screen readers.
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" disabled={busy}>
          <span className="max-w-32 truncate sm:max-w-64">{me.name}</span>{" "}
          <span className="font-normal text-muted-foreground">({me.role})</span>
          <ChevronDownIcon aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-auto min-w-48">
        <DropdownMenuLabel>{me.email}</DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={onLogOut}>
          <LogOutIcon aria-hidden />
          Log out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Tells admins if questions and answers are recorded, or only facts such as tokens and cost. */
function ContentLogging({ path }: { path: string }) {
  const { data, error, reload } = useData<TraceMode>("/settings/tracing");
  useEffect(() => reload(), [path, reload]); // somebody else may have changed it
  if (!data && !error) return null;
  // Without an answer, never claim that nothing is recorded.
  const mode = data?.trace_content_mode;
  const state = mode === "full" ? "on" : mode === "metadata" ? "off" : "unknown";
  const meaning = {
    on: "Traces record what people ask and what the AI answers",
    off: "Traces record tokens, cost and time, but no questions or answers",
    unknown: "This setting could not be loaded",
  }[state];
  const Icon = state === "off" ? EyeOffIcon : EyeIcon;
  return (
    <Badge
      variant="outline"
      className={`hidden sm:inline-flex ${state === "off" ? "" : "border-warning/60"}`}
      title={meaning}
    >
      <Icon aria-hidden />
      Content logging: {state}
      <span className="sr-only">. {meaning}</span>
    </Badge>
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
