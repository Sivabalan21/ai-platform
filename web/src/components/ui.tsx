import type { ComponentProps, ReactNode } from "react";

export const FIELD =
  "w-full rounded-md border border-stone-300 bg-white px-3 py-2 text-sm " +
  "focus:outline-2 focus:outline-teal-600 dark:border-stone-700 dark:bg-stone-900";

const BUTTONS = {
  main: "bg-teal-700 text-white hover:bg-teal-800",
  plain: "border border-stone-300 hover:bg-stone-100 dark:border-stone-700 dark:hover:bg-stone-800",
  danger: "text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950",
};

export function Button({
  look = "main",
  className = "",
  ...props
}: ComponentProps<"button"> & { look?: keyof typeof BUTTONS }) {
  return (
    <button
      type="button"
      {...props}
      className={`rounded-md px-3 py-2 text-sm font-medium disabled:opacity-50 ${BUTTONS[look]} ${className}`}
    />
  );
}

export function Field({ label, hint, ...props }: ComponentProps<"input"> & FieldTexts) {
  return (
    <Labelled label={label} hint={hint}>
      <input {...props} className={FIELD} />
    </Labelled>
  );
}

export function Area({ label, hint, ...props }: ComponentProps<"textarea"> & FieldTexts) {
  return (
    <Labelled label={label} hint={hint}>
      <textarea {...props} className={FIELD} />
    </Labelled>
  );
}

export function Select({ label, hint, ...props }: ComponentProps<"select"> & Partial<FieldTexts>) {
  const select = <select className={FIELD} {...props} />;
  return label ? (
    <Labelled label={label} hint={hint}>
      {select}
    </Labelled>
  ) : (
    select
  );
}

interface FieldTexts {
  label: string;
  hint?: string;
}

function Labelled({ label, hint, children }: FieldTexts & { children: ReactNode }) {
  return (
    <label className="block space-y-1 text-sm">
      <span className="font-medium">{label}</span>
      {children}
      {hint && <span className="block text-xs text-stone-500">{hint}</span>}
    </label>
  );
}

const NOTICES = {
  error: "border-red-300 bg-red-50 text-red-900 dark:bg-red-950 dark:text-red-100",
  warning: "border-amber-300 bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-100",
  info: "border-stone-300 bg-white dark:border-stone-700 dark:bg-stone-900",
};

export function Notice({ look = "info", children }: NoticeProps) {
  return (
    <div
      role={look === "error" ? "alert" : "status"}
      className={`rounded-md border px-4 py-3 text-sm ${NOTICES[look]}`}
    >
      {children}
    </div>
  );
}

interface NoticeProps {
  look?: keyof typeof NOTICES;
  children: ReactNode;
}

export function ErrorNotice({ text }: { text?: string | null }) {
  return text ? <Notice look="error">{text}</Notice> : null;
}

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="space-y-4 rounded-lg border border-stone-200 bg-white p-5 dark:border-stone-800 dark:bg-stone-900">
      {title && <h2 className="font-semibold">{title}</h2>}
      {children}
    </section>
  );
}

export function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm [&_td]:py-2 [&_td]:pr-4 [&_th]:py-2 [&_th]:pr-4">
        <thead className="border-b border-stone-200 text-stone-500 dark:border-stone-800">
          <tr>
            {head.map((name) => (
              <th key={name} className="font-medium">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-stone-100 dark:divide-stone-800">{children}</tbody>
      </table>
    </div>
  );
}

/** The frame of the pages before login. */
export function Centered({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto max-w-sm space-y-5 px-4 py-16">
      <h1 className="text-2xl font-semibold">{title}</h1>
      {children}
    </main>
  );
}
