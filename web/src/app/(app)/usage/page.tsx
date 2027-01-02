"use client";

import { DataTable, ErrorNotice, PageTitle, Section } from "@/components/blocks";
import { TableCell, TableRow } from "@/components/ui/table";
import { day, usd } from "@/lib/format";
import { useData } from "@/lib/hooks";
import type { Usage, UsageLine } from "@/lib/types";

const BARS = { ok: "bg-primary", warning: "bg-warning", blocked: "bg-destructive" };

export default function UsagePage() {
  const { data: usage, error } = useData<Usage>("/usage");
  return (
    <>
      <PageTitle title="Usage">What your organization spends on AI models this month.</PageTitle>
      <ErrorNotice text={error} />
      {usage && <Report usage={usage} />}
    </>
  );
}

function Report({ usage }: { usage: Usage }) {
  const budget = Number(usage.budget_usd);
  const percent = budget > 0 ? Math.round((Number(usage.spent_usd) / budget) * 100) : 0;
  return (
    <>
      <Section title={`Since ${day(usage.month_start)}`}>
        <p className="text-3xl font-semibold tabular-nums">
          {usd(usage.spent_usd)}{" "}
          <span className="text-base font-normal text-muted-foreground">
            of {usd(usage.budget_usd)}
          </span>
        </p>
        <div
          role="progressbar"
          aria-label="Budget used"
          aria-valuenow={Math.min(percent, 100)}
          className="h-2 overflow-hidden rounded-full bg-muted"
        >
          <div
            className={`h-full ${BARS[usage.status]}`}
            style={{ width: `${Math.min(percent, 100)}%` }}
          />
        </div>
        <p className="text-sm text-muted-foreground">
          {percent}% used. Calls: {usage.calls}. Starts again on {day(usage.resets_at)}.
          {Number(usage.estimated_usd) > 0 &&
            ` ${usd(usage.estimated_usd)} of it is an estimate, for calls that were cancelled or failed.`}
        </p>
      </Section>
      <div className="grid gap-6 md:grid-cols-2">
        <Split title="By model" lines={usage.by_model} />
        <Split title="By feature" lines={usage.by_feature} />
      </div>
      <Section title="By day">
        <DataTable head={["Day", "Calls", "Cost"]} rows={usage.by_day} empty="No calls yet.">
          {(line) => (
            <TableRow key={line.day} className="tabular-nums">
              <TableCell>{day(line.day)}</TableCell>
              <TableCell>{line.calls}</TableCell>
              <TableCell>{usd(line.cost_usd)}</TableCell>
            </TableRow>
          )}
        </DataTable>
      </Section>
    </>
  );
}

function Split({ title, lines }: { title: string; lines: UsageLine[] }) {
  return (
    <Section title={title}>
      <DataTable head={["Name", "Calls", "Tokens", "Cost"]} rows={lines} empty="No calls yet.">
        {(line) => (
          <TableRow key={line.name} className="tabular-nums">
            <TableCell>{line.name}</TableCell>
            <TableCell>{line.calls}</TableCell>
            <TableCell>{line.tokens.toLocaleString("en-US")}</TableCell>
            <TableCell>{usd(line.cost_usd)}</TableCell>
          </TableRow>
        )}
      </DataTable>
    </Section>
  );
}
