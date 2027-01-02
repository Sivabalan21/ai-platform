"use client";

import { FileTextIcon, GaugeIcon, MenuIcon, SquareTerminalIcon, UsersIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { Logo } from "./blocks";
import { Button } from "./ui/button";
import { Sheet, SheetContent, SheetDescription, SheetTitle, SheetTrigger } from "./ui/sheet";

const GROUPS = [
  {
    name: "Workspace",
    pages: [
      { href: "/documents", name: "Documents", needs: "documents:read", icon: FileTextIcon },
      { href: "/playground", name: "Playground", needs: "gateway:test", icon: SquareTerminalIcon },
    ],
  },
  {
    name: "Organization",
    pages: [
      { href: "/admin/members", name: "People", needs: "members:read", icon: UsersIcon },
      { href: "/usage", name: "Usage", needs: "usage:read", icon: GaugeIcon },
    ],
  },
];

interface Props {
  permissions: string[];
  onChoose?: () => void;
}

/** Shows only pages that the person may open. */
function Pages({ permissions, onChoose }: Props) {
  const area = usePathname().split("/")[1];
  const groups = GROUPS.map(({ name, pages }) => ({
    name,
    pages: pages.filter((page) => permissions.includes(page.needs)),
  })).filter(({ pages }) => pages.length > 0);
  return (
    <nav aria-label="Main" className="space-y-5 p-3">
      {groups.map((group) => (
        <div key={group.name} className="space-y-1">
          <p className="px-2 text-xs font-medium text-muted-foreground">{group.name}</p>
          {group.pages.map(({ href, name, icon: Icon }) => (
            <Link
              key={href}
              href={href}
              onClick={onChoose}
              aria-current={area === href.split("/")[1] ? "page" : undefined}
              className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm outline-none hover:bg-sidebar-accent/60 focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current]:bg-sidebar-accent aria-[current]:font-medium aria-[current]:text-sidebar-accent-foreground"
            >
              <Icon className="size-4" aria-hidden />
              {name}
            </Link>
          ))}
        </div>
      ))}
    </nav>
  );
}

const TOP = "flex h-14 shrink-0 items-center border-b px-4";

export function Sidebar({ permissions }: Props) {
  return (
    <aside className="sticky top-0 hidden h-svh w-56 shrink-0 flex-col overflow-y-auto border-r bg-sidebar md:flex">
      <div className={TOP}>
        <Logo />
      </div>
      <Pages permissions={permissions} />
    </aside>
  );
}

/** The same pages on a small screen, behind a button. */
export function MobileMenu({ permissions }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open the menu">
          <MenuIcon />
        </Button>
      </SheetTrigger>
      <SheetContent side="left" className="gap-0 bg-sidebar">
        <SheetTitle className={TOP}>
          <Logo />
        </SheetTitle>
        <SheetDescription className="sr-only">The pages you can open</SheetDescription>
        <Pages permissions={permissions} onChoose={() => setOpen(false)} />
      </SheetContent>
    </Sheet>
  );
}
