/** What our pages are built from: the components in ui/, put together the way we always use them. */

import { CircleAlertIcon, InfoIcon, LayersIcon, TriangleAlertIcon } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { ThemeToggle } from "./theme-toggle";
import { Alert, AlertDescription } from "./ui/alert";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { NativeSelect } from "./ui/native-select";
import { Skeleton } from "./ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./ui/table";
import { Textarea } from "./ui/textarea";

interface FieldTexts {
  label: string;
  hint?: string;
}

function Labelled({ label, hint, children }: FieldTexts & { children: ReactNode }) {
  return (
    <Label className="flex-col items-stretch gap-1.5">
      <span>{label}</span>
      {children}
      {hint && <span className="text-xs font-normal text-muted-foreground">{hint}</span>}
    </Label>
  );
}

export function Field({ label, hint, ...props }: ComponentProps<"input"> & FieldTexts) {
  return (
    <Labelled label={label} hint={hint}>
      <Input {...props} />
    </Labelled>
  );
}

export function Area({ label, hint, ...props }: ComponentProps<"textarea"> & FieldTexts) {
  return (
    <Labelled label={label} hint={hint}>
      <Textarea {...props} />
    </Labelled>
  );
}

export function Select({
  label,
  hint,
  ...props
}: ComponentProps<typeof NativeSelect> & FieldTexts) {
  return (
    <Labelled label={label} hint={hint}>
      <NativeSelect className="w-full" {...props} />
    </Labelled>
  );
}

const NOTICES = {
  error: { icon: CircleAlertIcon, color: "border-destructive/40 [&>svg]:text-destructive" },
  warning: { icon: TriangleAlertIcon, color: "border-warning/50 [&>svg]:text-warning" },
  info: { icon: InfoIcon, color: "[&>svg]:text-muted-foreground" },
};

export function Notice({
  look = "info",
  children,
}: {
  look?: keyof typeof NOTICES;
  children: ReactNode;
}) {
  const { icon: Icon, color } = NOTICES[look];
  return (
    <Alert role={look === "error" ? "alert" : "status"} className={`px-3 py-2.5 ${color}`}>
      <Icon aria-hidden />
      <AlertDescription className="text-foreground">{children}</AlertDescription>
    </Alert>
  );
}

export function ErrorNotice({ text }: { text?: string | null }) {
  return text ? <Notice look="error">{text}</Notice> : null;
}

export function PageTitle({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        <p className="text-sm text-muted-foreground">{children}</p>
      </div>
      {actions && <div className="flex gap-2">{actions}</div>}
    </div>
  );
}

export function Section({
  title,
  badge,
  children,
}: {
  title?: string;
  badge?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section>
      <Card>
        {title && (
          <CardHeader className="flex items-center gap-2">
            <CardTitle>
              <h2>{title}</h2>
            </CardTitle>
            {badge}
          </CardHeader>
        )}
        <CardContent className="space-y-4">{children}</CardContent>
      </Card>
    </section>
  );
}

/** Without rows it is still loading, unless that failed. The page says why it failed. */
export function DataTable<Row>({
  head,
  rows,
  failed = false,
  empty,
  children,
}: {
  head: string[];
  rows?: Row[];
  failed?: boolean;
  empty: string;
  children: (row: Row) => ReactNode;
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          {head.map((name) => (
            <TableHead key={name} className="text-muted-foreground">
              {name || <span className="sr-only">Actions</span>}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows?.map(children)}
        {!rows?.length && !failed && (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={head.length} className="py-6 text-center text-muted-foreground">
              {rows ? (
                empty
              ) : (
                <>
                  <span className="sr-only">Loading…</span>
                  <Skeleton className="h-4 w-full" />
                </>
              )}
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  );
}

export function Logo() {
  return (
    <span className="flex items-center gap-2 font-semibold">
      <span className="rounded-md bg-primary p-1 text-primary-foreground">
        <LayersIcon className="size-4" aria-hidden />
      </span>
      AI Platform
    </span>
  );
}

/** The frame of the pages before login. */
export function Centered({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-svh flex-col bg-sidebar">
      <header className="flex items-center justify-between p-4">
        <Logo />
        <ThemeToggle />
      </header>
      <main className="mx-auto w-full max-w-sm px-4 pt-[8vh] pb-16">
        <Card className="[--card-spacing:--spacing(6)]">
          <CardContent className="space-y-5">
            <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
            {children}
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
