#!/usr/bin/env bash
# PostToolUse hook: format files Claude just edited. Always exits 0 so it never blocks work.
file=$(jq -r '.tool_input.file_path // empty' 2>/dev/null)
[ -z "$file" ] && exit 0
cd "$CLAUDE_PROJECT_DIR" || exit 0
case "$file" in
  *.py)  (cd api || exit; uv run ruff check --fix --quiet "$file"; uv run ruff format "$file") >/dev/null 2>&1 ;;
  *.ts|*.tsx|*.js|*.css|*.json) (cd web && pnpm exec prettier --write "$file") >/dev/null 2>&1 ;;
esac
exit 0
