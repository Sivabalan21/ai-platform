"use client";

import { useEffect, useRef, useState } from "react";
import { Area, ErrorNotice, Field, PageTitle, Section, Select } from "@/components/blocks";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { json, send } from "@/lib/api";
import { useAction, useData } from "@/lib/hooks";
import { readEvents } from "@/lib/sse";
import type { Model } from "@/lib/types";

interface End {
  finish_reason: string;
  usage: { input_tokens: number; output_tokens: number };
}

export default function PlaygroundPage() {
  const models = useData<Model[]>("/gateway/models");
  const { busy, error, run } = useAction();
  const [chosen, setChosen] = useState("");
  const [prompt, setPrompt] = useState("");
  const [maxTokens, setMaxTokens] = useState(1024);
  const [answer, setAnswer] = useState("");
  const [note, setNote] = useState("");
  const controller = useRef<AbortController | null>(null);
  const model = chosen || models.data?.[0]?.name || "";

  useEffect(() => () => controller.current?.abort(), []); // leaving the page stops the model

  const ask = () =>
    run(async () => {
      const stop = new AbortController();
      controller.current = stop;
      setAnswer("");
      setNote("");
      try {
        const body = { model, prompt, max_tokens: maxTokens, stream: true };
        const response = await send("/gateway/test", {
          ...json("POST", body),
          signal: stop.signal,
        });
        let finished = false;
        for await (const { name, data } of readEvents(response.body!)) {
          if (name === "text") {
            const { text } = data as { text: string };
            setAnswer((old) => old + text);
          } else if (name === "end") {
            const { finish_reason, usage } = data as End;
            finished = true;
            setNote(
              `${usage.input_tokens} tokens in, ${usage.output_tokens} out.` +
                (finish_reason === "length" ? " Cut off at the limit of the answer." : ""),
            );
          } else if (name === "error") {
            throw new Error(`The model stopped: ${(data as { kind: string }).kind}`);
          }
        }
        if (!finished) throw new Error("The connection ended before the answer was complete");
      } catch (caught) {
        if (!stop.signal.aborted) throw caught;
        setNote("Stopped.");
      }
    });

  return (
    <>
      <PageTitle title="Playground">Send a prompt to a model and see what it answers.</PageTitle>
      <Section>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void ask();
          }}
        >
          <ErrorNotice text={models.error} />
          {models.data?.length === 0 && (
            <ErrorNotice text="No AI provider is set up. Add a key to .env and restart the API." />
          )}
          <div className="grid gap-4 md:grid-cols-2">
            <Select label="Model" value={model} onChange={(event) => setChosen(event.target.value)}>
              {models.data?.map(({ name, provider }) => (
                <option key={name} value={name}>
                  {name} ({provider})
                </option>
              ))}
            </Select>
            <Field
              label="Longest answer, in tokens"
              type="number"
              min={1}
              max={4096}
              required
              value={maxTokens}
              onChange={(event) => setMaxTokens(event.target.valueAsNumber || 1)}
            />
          </div>
          <Area
            label="Prompt"
            rows={4}
            required
            maxLength={10_000}
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
          />
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !model}>
              {busy ? "Answering…" : "Send"}
            </Button>
            {busy && (
              <Button type="button" variant="outline" onClick={() => controller.current?.abort()}>
                Stop
              </Button>
            )}
          </div>
        </form>
      </Section>
      <ErrorNotice text={error} />
      {(answer || note) && (
        <Section
          title="Answer"
          badge={<Badge variant="secondary">AI-generated, can be wrong</Badge>}
        >
          {/* React shows this as plain text, so HTML from a model cannot run. */}
          <p data-testid="answer" className="text-sm leading-6 whitespace-pre-wrap">
            {answer}
          </p>
          <p className="text-xs text-muted-foreground">{note}</p>
        </Section>
      )}
    </>
  );
}
