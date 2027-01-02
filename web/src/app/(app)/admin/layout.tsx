"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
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
      <h1 className="text-2xl font-semibold">People</h1>
      <nav
        aria-label="People"
        className="flex gap-5 border-b border-stone-200 text-sm dark:border-stone-800"
      >
        {TABS.filter((tab) => permissions.includes(tab.needs)).map((tab) => (
          <Link
            key={tab.href}
            href={tab.href}
            aria-current={path === tab.href ? "page" : undefined}
            className="-mb-px border-b-2 border-transparent pb-2 text-stone-500 aria-[current]:border-teal-700 aria-[current]:text-teal-700 dark:aria-[current]:text-teal-400"
          >
            {tab.name}
          </Link>
        ))}
      </nav>
      {children}
    </>
  );
}
