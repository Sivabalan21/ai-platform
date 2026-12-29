"""Tests for guard_bash.py. Run: python3 -m unittest discover -s .claude/hooks"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("guard_bash.py")


def make_repo(path: Path, branch: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), *identity, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    if branch != "main":
        subprocess.run(["git", "-C", str(path), "switch", "-q", "-c", branch], check=True)


class GuardTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.on_main, self.on_feature, self.other = root / "a", root / "b", root / "notes"
        make_repo(self.on_main, "main")
        make_repo(self.on_feature, "feat/x")
        make_repo(self.other, "main")

    def run_hook(self, stdin: str, project: Path) -> int:
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
        return subprocess.run([sys.executable, str(HOOK)], input=stdin, text=True, env=env, capture_output=True).returncode

    def assert_all(self, project: Path, commands: list[str], expected: int) -> None:
        for command in commands:
            with self.subTest(command=command):
                stdin = json.dumps({"cwd": str(project), "tool_input": {"command": command}})
                self.assertEqual(self.run_hook(stdin, project), expected)

    def test_blocks_on_any_branch(self) -> None:
        self.assert_all(
            self.on_feature,
            [
                "git push origin main",
                "git push origin HEAD:main",
                "git push origin feat/x:refs/heads/main",
                "git push origin --delete main",
                "git push --all",
                "git push --mirror",
                "git push --force",
                "git push -f origin feat/x",
                "git push -uf origin feat/x",
                "git push --force-with-lease",
                "git push origin +feat/x",
                f"git -C {self.on_feature} push origin main",
                "git status && git push origin main",
                "git status\ngit push origin main",
                "GIT_TRACE=1 git push origin main 2>&1 | tail",
                "bash -c 'git push origin main'",
                "git switch main && git commit -m x",
                "git push origin main 'unclosed",
                "git push origin heads/main",
                "git push origin main>/dev/null",
                "git push origin HEAD:main>/dev/null 2>&1",
                "until git push origin main; do sleep 1; done",
                "bash <<'EOF'\ngit push origin main\nEOF",
                "cat > n.md <<'EOF'\ntext\nEOF\ngit push origin main",
                "git status # note\ngit push origin main",
                "timeout 60 git push --force origin feat/x",
                "timeout -k 5 30 git push origin main",
                "bash -lc 'git push origin main'",
                "env -u X git push origin main",
                "sudo -u me git push origin main",
                "git switch main && cd . && git push",
                "git switch - && git commit -m x",
            ],
            2,
        )

    def test_blocks_on_main(self) -> None:
        self.assert_all(
            self.on_main,
            [
                "git push",
                "git push 2>&1",
                "git push origin",
                "git push origin 2>&1",
                "git push -u origin HEAD",
                "git commit -m x",
                "git -c a.b=c commit -m x",
                "git push origin $(git branch --show-current)",
                'git push origin "$(git rev-parse --abbrev-ref HEAD)"',
                "B=main; git push origin $B",
                f"git -C {self.other} switch -c feat/z && git commit -m x",
            ],
            2,
        )

    def test_failed_branch_creation_does_not_count_as_a_switch(self) -> None:
        subprocess.run(["git", "-C", str(self.on_main), "branch", "taken"], check=True)
        self.assert_all(self.on_main, ["git switch -c taken\ngit commit -m x"], 2)
        self.assert_all(self.on_main, ["git switch -C taken && git commit -m x"], 0)

    def test_allows_harmless(self) -> None:
        self.assert_all(
            self.on_feature,
            [
                "git push",
                "git push -u origin feat/x",
                "git push origin fix/main-menu",
                "git commit -m 'stop push to main'",
                "echo 'git push origin main'",
                "git log origin/main",
                "echo 'unclosed",
                "git push origin feat/x # not main",
                "git status # don't commit yet",
                "git commit -m 'fix #12' && git push",
                "cat > n.md <<'EOF'\ngit push origin main\nEOF",
                "git commit -F - <<'EOF'\nfeat: don't break it\nEOF",
                "git commit -m \"$(cat <<'EOF'\ndocs: 5\" screen\nEOF\n)\"",
                "git push -ofoo origin feat/x",
                "git commit -m 'a>b and main>x'",
                "git push origin feat/x>/dev/null 2>&1",
                "git push origin $(git branch --show-current)",
                "git checkout main -- file.txt && git commit -m x",
                f"git -C {self.other} checkout main && git commit -m x",
            ],
            0,
        )
        self.assert_all(
            self.on_main,
            [
                "git pull",
                "git push origin v0.1.0",
                "git switch -c feat/y && git commit -m x && git push -u origin HEAD",
                "git switch -c feat/z && cd . && git commit -m x",
                "git switch --create feat/y && git commit -m x",
                "git checkout -qb feat/z && git commit -m x",
                "git switch --track origin/feat/z && git commit -m x",
                f"git -C {self.other} commit -m x",
                f"cd {self.other} && git commit -m x && git push origin main",
            ],
            0,
        )

    def test_blocks_unreadable_input(self) -> None:
        for stdin in ["", "not json", "{}"]:
            with self.subTest(stdin=stdin):
                self.assertEqual(self.run_hook(stdin, self.on_main), 2)


if __name__ == "__main__":
    unittest.main()
