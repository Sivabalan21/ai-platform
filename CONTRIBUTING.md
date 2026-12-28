# Working practices

## Branches and pull requests
- One branch per change, named `<type>/<topic>`: `feat/llm-gateway`. Never commit or push to `main` directly.
- Open a pull request for each change using the template; merge after CI is green
  and you have reviewed it yourself.
- Protect `main` on GitHub: require a pull request, passing CI checks, and no force pushes.

## Commit messages (Conventional Commits)
`<type>(<scope>): <summary>` — types: feat, fix, test, refactor, docs, chore, ci, perf.
Examples: `feat(rag): add hybrid retrieval with RRF`, `fix(auth): revoke family on token reuse`.

## Releases
Tag milestones with semantic versions: `v0.1.0` (Milestone 1), `v0.2.0` (Milestone 2), `v1.0.0` (first full release).
Keep `CHANGELOG.md` updated per release.

## Reviews
1. `/code-review` (or the code-reviewer subagent) before opening the pull request.
2. Claude Code Review or the Claude GitHub Action on the pull request, if set up.
3. Your own read-through: merge only what you can explain.

## Decisions and incidents
- Non-obvious decisions: an ADR in `docs/adr/`.
- Serious bugs: a short blameless postmortem in `docs/postmortems/` (what happened, impact,
  root cause, fix, prevention).
