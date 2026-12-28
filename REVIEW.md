# Review guidelines (read by Claude Code Review and the code-reviewer subagent)

Review every change against these, in priority order. Flag only real problems; skip style nits
that ruff, mypy or prettier already enforce.

## Must flag (high severity)
- Tenant isolation: a new tenant-owned table, cache key, index, trace, queue message or file path
  without `org_id` scoping, RLS policy or an isolation test.
- Retrieval or tool access that filters permissions AFTER ranking or not at all.
- Any LLM call that bypasses the gateway module.
- Secrets in code, logs, test fixtures, traces or error messages.
- LLM-written code executed outside the sandbox; agent external writes (PRs, Jira, Slack)
  without approval and an idempotency key.
- Generated SQL executed without the read-only role and sqlglot validation.
- Retrieved text or tool output treated as instructions.

## Should flag (medium)
- Missing or weak tests for new behavior; tests that only cover the happy path.
- Golden/eval data used for training or few-shot examples.
- Metrics reported without confidence intervals or sample size.
- Breaking API changes without a note in the PR description.
- Unbounded loops, missing timeouts, retries on non-retryable errors.
