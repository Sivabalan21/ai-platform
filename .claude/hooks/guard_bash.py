"""PreToolUse hook for Bash: keep `main` safe from direct commits and pushes.

Blocks force pushes everywhere, and commits or pushes to main in this repository.
Exit code 2 blocks the command and shows the message to Claude. This catches mistakes,
not determined bypasses; the GitHub ruleset on `main` is the real protection.

Known limits: git inside a quoted "$(...)", a `cd` inside (...) that leaks out, local merges
or cherry-picks on main (pushing them is still blocked), a branch name held in a variable,
long options such as `sudo --user NAME`, and heredocs sent to a shell by its full path.
Deleting a branch and recreating it in one command is blocked on main; use two commands.
"""

import json
import os
import re
import shlex
import subprocess
import sys

PROTECTED = {"main", "master"}
SEPARATORS = set(";&|()\n")
# Words that run the command after them, with the short options that take a value.
PREFIXES = {
    **dict.fromkeys(["command", "exec", "time", "nohup", "if", "then", "else", "do", "while", "until", "!", "{"], ""),
    **{"sudo": "ugpC", "env": "uC", "timeout": "sk", "nice": "n"},
}
SHELLS = {"bash", "sh", "zsh"}
GIT_VALUE_OPTIONS = {"-c", "--git-dir", "--work-tree", "--namespace"}
PUSH_VALUE_OPTIONS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}


class Blocked(Exception):
    """The command must not run."""


def git(cwd: str, *args: str) -> str:
    result = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
    return result.stdout.strip() if result.returncode == 0 else ""


def strip_heredocs(command: str) -> str:
    """Remove heredoc bodies, which are data, unless a shell on the same line would run them."""
    lines = command.split("\n")
    kept: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        runs_body = re.search(r"(^|[\s|;&(])(ba|z)?sh(\s|$)", line)
        for match in re.finditer(r"""(?<!<)<<(?!<)-?\s*(['"]?)(\w+)\1""", line):
            end = next((j for j in range(i, len(lines)) if lines[j].lstrip("\t") == match[2]), None)
            if end is None:
                break
            if runs_body:
                kept.extend(lines[i:end])
            i = end + 1
    return "\n".join(kept)


def strip_comments(command: str) -> str:
    """Remove unquoted # comments. Quoted strings match first, so a # inside them survives."""
    pattern = r"""('[^']*'|"(?:\\.|[^"\\])*"|\\.)|(?<![^\s;&|()])#[^\n]*"""
    return re.sub(pattern, lambda match: match[1] or "", command, flags=re.DOTALL)


def separate_redirects(command: str) -> str:
    """Put a space before an unquoted > or <, so `main>/dev/null` is read as `main`."""
    pattern = r"""('[^']*'|"(?:\\.|[^"\\])*"|\\.)|(?<=[^\s\d&<>])([<>])"""
    return re.sub(pattern, lambda match: match[1] or f" {match[2]}", command, flags=re.DOTALL)


def unwrap(words: list[str]) -> list[str]:
    """Drop VAR=value, sudo, timeout 60 and similar from the front of a command."""
    while words and (words[0] in PREFIXES or re.match(r"\w+=", words[0])):
        prefix, words = words[0], words[1:]
        while prefix in PREFIXES and words and words[0].startswith("-"):
            takes_value = len(words[0]) == 2 and words[0][1] in PREFIXES[prefix]
            words = words[2:] if takes_value else words[1:]
        if prefix == "timeout":
            words = words[1:]  # the duration
    return words


def split_commands(command: str) -> list[list[str]]:
    """Split a shell line into simple commands, respecting quotes and dropping redirections."""
    command = strip_comments(strip_heredocs(command).replace("\\\n", " "))
    command = separate_redirects(command)
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands: list[list[str]] = [[]]
    skip_next = False
    for token in lexer:
        if token and set(token) <= SEPARATORS:
            commands.append([])
            skip_next = False
        elif skip_next:
            skip_next = False
        elif re.match(r"\d*[<>]", token):
            skip_next = token[-1] in "<>"
        else:
            commands[-1].append(token)
    return [words for words in commands if words]


class Guard:
    def __init__(self, cwd: str, project: str) -> None:
        self.cwd = cwd
        self.project = project
        self.switched: dict[str, str] = {}  # worktree -> branch chosen earlier in this command line

    def check(self, command: str) -> None:
        for words in split_commands(command):
            words = unwrap(words)
            if not words:
                continue
            name, args = os.path.basename(words[0]), words[1:]
            if name == "cd" and args:
                self.cwd = self.resolve(self.cwd, args[-1])
            elif name in SHELLS:
                for flag, script in zip(args, args[1:]):
                    if re.fullmatch(r"-[a-z]*c", flag):
                        self.check(script)
                        break
            elif name == "eval":
                self.check(" ".join(args))
            elif name == "git":
                self.check_git(args)

    def resolve(self, base: str, path: str) -> str:
        target = os.path.join(base, os.path.expanduser(os.path.expandvars(path)))
        return target if os.path.isdir(target) else self.project  # unknown: assume this repo

    def check_git(self, args: list[str]) -> None:
        cwd = self.cwd
        while args and args[0].startswith("-"):
            if args[0] == "-C" and len(args) > 1:
                cwd = self.resolve(cwd, args[1])
            args = args[2:] if args[0] in GIT_VALUE_OPTIONS | {"-C"} else args[1:]
        if not args:
            return
        subcommand, rest = args[0], args[1:]
        if subcommand in {"switch", "checkout"}:
            self.track_switch(cwd, subcommand, rest)
        elif subcommand == "commit" and self.is_project(cwd) and self.branch(cwd) in PROTECTED:
            raise Blocked("never commit to main. Create a <type>/<topic> branch first.")
        elif subcommand == "push":
            self.check_push(cwd, rest)

    def track_switch(self, cwd: str, subcommand: str, args: list[str]) -> None:
        names = [arg for arg in args if arg == "-" or not arg.startswith("-")]
        long_create = {"--create", "--force-create", "--orphan"}
        creates = any(arg in long_create or re.fullmatch(r"-[a-zA-Z]*[bBcC]", arg) for arg in args)
        restores_files = subcommand == "checkout" and ("--" in args or len(names) > 1)
        if not names or (restores_files and not creates):
            return
        name = names[0]
        forced = any(arg == "--force-create" or re.fullmatch(r"-[a-zA-Z]*[BC]", arg) for arg in args)
        if creates and not forced and git(cwd, "rev-parse", "--verify", f"refs/heads/{name}"):
            return  # the branch exists, so this switch will fail and leave us where we are
        if name == "-":
            name = git(cwd, "rev-parse", "--abbrev-ref", "@{-1}")
        elif not creates and ("--track" in args or "-t" in args):
            name = name.partition("/")[2]  # origin/feat/x creates feat/x
        elif not creates and not any(
            git(cwd, "rev-parse", "--verify", ref) for ref in (f"refs/heads/{name}", f"refs/remotes/origin/{name}")
        ):
            return
        self.switched[git(cwd, "rev-parse", "--show-toplevel")] = name

    def branch(self, cwd: str) -> str:
        switched = self.switched.get(git(cwd, "rev-parse", "--show-toplevel"))
        return switched or git(cwd, "branch", "--show-current")

    def is_project(self, cwd: str) -> bool:
        """True for this repo and its worktrees, so other repos may use main."""
        query = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        return git(cwd, *query) == git(self.project, *query)

    def check_push(self, cwd: str, args: list[str]) -> None:
        positional: list[str] = []
        flags: list[str] = []
        while args:
            arg, args = args[0], args[1:]
            if arg in PUSH_VALUE_OPTIONS:
                args = args[1:]
            elif arg.startswith("-"):
                flags.append(arg)
            else:
                positional.append(arg)
        refspecs = positional[1:]

        forced = any(flag.startswith("--force") or re.match(r"-[a-np-zA-Z]*f", flag) for flag in flags)
        if forced or "--mirror" in flags or any(ref.startswith("+") for ref in refspecs):
            raise Blocked("force push is not allowed. Ask the owner.")
        if not self.is_project(cwd):
            return
        if "--all" in flags or "--branches" in flags:
            raise Blocked("this would push every branch, including main. Name one branch.")
        for ref in refspecs or ["HEAD"]:
            target = ref.rsplit(":", 1)[-1].removeprefix("refs/").removeprefix("heads/")
            if target in {"HEAD", "@"} or "$" in target or "`" in target:  # assume $(...) is this branch
                target = self.branch(cwd)
            if target in PROTECTED or ref == ":":
                raise Blocked("never push to main. Push your branch and open a pull request.")


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        command = payload["tool_input"]["command"]
        project = os.environ.get("CLAUDE_PROJECT_DIR") or payload["cwd"]
        cwd = payload.get("cwd") or project
    except (ValueError, KeyError, TypeError) as error:
        print(f"Blocked by hook: could not read the hook input ({error!r}).", file=sys.stderr)
        return 2
    try:
        Guard(cwd, project).check(command)
    except Blocked as reason:
        print(f"Blocked by hook: {reason}", file=sys.stderr)
        return 2
    except ValueError:  # unbalanced quotes: only matters if git could be writing
        if re.search(r"\bgit\b.*\b(push|commit)\b", command, re.DOTALL):
            print("Blocked by hook: could not parse this git command. Simplify it.", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
