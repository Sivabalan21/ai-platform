#!/usr/bin/env bash
# PreToolUse hook for Bash: block pushes to main and force pushes. Exit code 2 blocks the command
# and shows the message to Claude.
cmd=$(jq -r '.tool_input.command // empty' 2>/dev/null)
if echo "$cmd" | grep -Eq 'git push.*(--force|-f( |$))'; then
  echo "Blocked by hook: force push is not allowed. Ask the owner." >&2; exit 2
fi
if echo "$cmd" | grep -Eq 'git push.*\b(main|master)\b'; then
  echo "Blocked by hook: never push to main. Push the day branch and open a pull request." >&2; exit 2
fi
exit 0
