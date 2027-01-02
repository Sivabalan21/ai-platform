"use client";

import { Card, ErrorNotice, Table } from "@/components/ui";
import { day, usd } from "@/lib/format";
import { useData } from "@/lib/hooks";
import type { Usage, UsageLine } from "@/lib/types";

const BARS = { ok: "bg-teal-600", warning: "bg-amber-500", blocked: "bg-red-600" };

export default function UsagePage() {
  const { data: usage, error } = useData<Usage>("/usage");
  return (
    <>
      <h1 className="text-2xl font-semibold">Usage</h1>
      <ErrorNotice text={error} />
      {usage && <Report usage={usage} />}
    </>
  );
}

function Report({ usage }: { usage: Usage }) {
  const budget = Number(usage.budget_usd);
  const percent = budget > 0 ? Math.round((Number(usage.spent_usd) / budget) * 100) : 100;
  return (
    <>
      <Card title={`Since ${day(usage.month_start)}`}>
        <p className="text-3xl font-semibold tabular-nums">
          {usd(usage.spent_usd)}{" "}
          <span className="text-base font-normal text-stone-500">of {usd(usage.budget_usd)}</span>
        </p>
        <div
          role="progressbar"
          aria-label="Budget used"
          aria-valuenow={Math.min(percent, 100)}
          className="h-2 overflow-hidden rounded bg-stone-200 dark:bg-stone-800"
        >
          <div
            className={`h-full ${BARS[usage.status]}`}
            style={{ width: `${Math.min(percent, 100)}%` }}
          />
        </div>
        <p className="text-sm text-stone-500">
          {percent}% used. Calls: {usage.calls}. Starts again on {day(usage.resets_at)}.
          {Number(usage.estimated_usd) > 0 &&
            ` ${usd(usage.estimated_usd)} of it is an estimate, for calls that were cancelled or failed.`}
        </p>
      </Card>
      <div className="grid gap-6 md:grid-cols-2">
        <Split title="By model" lines={usage.by_model} />
        <Split title="By feature" lines={usage.by_feature} />
      </div>
      <Card title="By day">
        <Table head={["Day", "Calls", "Cost"]}>
          {usage.by_day.map((line) => (
            <tr key={line.day} className="tabular-nums">
              <td>{day(line.day)}</td>
              <td>{line.calls}</td>
              <td>{usd(line.cost_usd)}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}

function Split({ title, lines }: { title: string; lines: UsageLine[] }) {
  return (
    <Card title={title}>
      <Table head={["Name", "Calls", "Tokens", "Cost"]}>
        {lines.map((line) => (
          <tr key={line.name} className="tabular-nums">
            <td>{line.name}</td>
            <td>{line.calls}</td>
            <td>{line.tokens.toLocaleString("en-US")}</td>
            <td>{usd(line.cost_usd)}</td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}
