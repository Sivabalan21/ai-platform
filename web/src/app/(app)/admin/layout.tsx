"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { PageTitle } from "@/components/blocks";
import { useMe } from "@/components/shell";

const TABS = [
  { href: "/admin/members", name: "Members", needs: "members:read" },
  { href: "/admin/roles", name: "Roles", needs: "members:read" },
  { href: "/admin/invites", name: "Invites", needs: "members:invite" },
  { href: "/admin/requests", name: "Join requests", needs: "members:invite" },
];

export default function AdminLayout({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { permissions } = useMe();
  return (
    <>
      <PageTitle title="People">Who belongs to your organization, and what they may do.</PageTitle>
      <nav aria-label="People" className="flex gap-5 overflow-x-auto border-b text-sm">
        {TABS.filter((tab) => permissions.includes(tab.needs)).map((tab) => (
          <Link
            key={tab.href}
            href={tab.href}
            aria-current={path === tab.href ? "page" : undefined}
            className="shrink-0 rounded-t-sm border-b-2 border-transparent pb-2 text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset aria-[current]:border-primary aria-[current]:font-medium aria-[current]:text-foreground"
          >
            {tab.name}
          </Link>
        ))}
      </nav>
      {children}
    </>
  );
}
