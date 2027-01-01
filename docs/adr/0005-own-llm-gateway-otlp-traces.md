# ADR 0005: Call LLMs through our own gateway, and send traces with plain OpenTelemetry

- Status: accepted
- Date: 2027-01-01

## Context
Several features will call language models from Anthropic, OpenAI and Ollama. For every call we must know who made it,
what it cost and how long it took, and later we must enforce budgets. We also want to look at single calls in Langfuse.

Prompts and answers can contain customer documents. They may reach a trace only when the organization allows it, so we
must control everything that is sent to Langfuse.

## Options considered
For the calls:
1. **Each feature uses the provider's SDK.**
   - Pros: nothing to build.
   - Cons: every feature has to remember costs, retries and limits. One that forgets is invisible.
2. **A ready-made gateway, such as LiteLLM.**
   - Pros: supports many providers at once.
   - Cons: another dependency that sees every prompt and key. Our organizations, permissions and trace rules would still
     have to be built around it.
3. **Our own module inside the API.**
   - Pros: small, and the usage row is written under the same row-level security as all other data.
   - Cons: we maintain the adapters, the price list and the retry rules.

For the traces:
1. **The Langfuse SDK.**
   - Pros: less code, and it knows Langfuse's own field names.
   - Cons: made to capture inputs and outputs for us, which is what we must control. It ties our code to one product.
2. **The OpenTelemetry SDK, sending to Langfuse's OTLP endpoint.**
   - Pros: an open standard. It captures nothing by itself, so a trace holds only what we put in it.
   - Cons: we translate our fields into Langfuse's names by hand.

## Decision
We build our own gateway module in `api/app/gateway/`, and no other code may import a provider SDK. Traces use the
OpenTelemetry SDK. The code that fills a trace receives only the result of `build_trace_payload()`, never the call
itself, so there is one place that decides what leaves the system.

## Consequences
- Easier: usage rows and traces are written for every feature, without any work in the feature. If a row cannot be
  saved, its numbers go to the log.
- Easier: another tracing product that accepts OTLP needs a new address and new field names, not new instrumentation.
- Harder: a new provider needs an adapter, unless it offers an API compatible with one that we support.
- Watch: prices are in `api/app/gateway/models.yaml` and must be updated by hand when a provider changes them.
- Watch: traces can be lost, for example while Langfuse is down. The `llm_calls` table is the record for costs, and
  Langfuse is only for looking into calls.
- Watch: `TRACE_CONTENT_MODE=full` applies to every organization that has not chosen a mode itself, and this is not in
  the audit log. It is meant for local development. The default is `metadata`.
- Watch: when the API stops while Langfuse hangs, it waits a few seconds and then drops the remaining traces.
- Watch: our tracer is not the global one. If it were, other libraries could send prompts past our rules. Tracing of
  web requests or database queries has to keep this separation.
- Revisit when several services need to call models. The module could then become a service of its own.

## Evidence
- `api/tests/llmops/test_tracing.py`: in `metadata` mode, a marker in the prompt and the answer appears in no trace or
  log. Calls still work when Langfuse cannot be reached. The request that Langfuse receives is checked too.
- One normal and one streamed call per provider, compared by hand on 2027-01-01: tokens, cost, latency, time to first
  token and trace id in Langfuse were the same as in `llm_calls`.
