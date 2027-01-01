"""The secrets are put together here, so that secret scanners do not report this file."""

import time

import pytest

from app.llmops.scrubbing import REDACTED, scrub

LETTERS = "aB3dE5gH7jK9mN1pQ2rS"  # pragma: allowlist secret
BEGIN = "-----BEGIN RSA PRIVATE" + " KEY-----"
PGP = "-----BEGIN PGP PRIVATE" + " KEY BLOCK-----"


@pytest.mark.parametrize(
    "secret",
    [
        f"sk-ant-api03-{LETTERS}",
        f"sk-proj-{LETTERS}",
        f"sk-lf-{LETTERS}",
        "AKIA" + "ABCDEFGH12345678",
        "AIza" + LETTERS * 2,
        "GOCSPX-" + LETTERS,
        "ya29." + LETTERS,
        "ghp_" + LETTERS * 2,
        "glpat-" + LETTERS,
        "hf_" + LETTERS * 2,
        "npm_" + LETTERS * 2,
        "github_pat_" + LETTERS,
        "xoxb-" + LETTERS,
        f"eyJ{LETTERS}.{LETTERS}.{LETTERS}",
        f"eyJ{LETTERS}.{LETTERS * 500}.{LETTERS}",
        f"{BEGIN}\n{LETTERS}\n{BEGIN.replace('BEGIN', 'END')}",
        f"{PGP}\n{LETTERS}\n{PGP.replace('BEGIN', 'END')}",
        f"{BEGIN}\n{LETTERS}",  # cut off
    ],
)
def test_known_formats_are_removed(secret: str) -> None:
    assert scrub(f"before {secret}") == f"before {REDACTED}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("DB_PASSWORD=hunter2hunter2", f"DB_PASSWORD={REDACTED}"),
        ('{"api_key": "abcdef123"}', f'{{"api_key": "{REDACTED}"}}'),  # pragma: allowlist secret
        (f"Authorization: Bearer {LETTERS}", f"Authorization: Bearer {REDACTED}"),
        (f"Authorization: Basic {LETTERS}==", f"Authorization: Basic {REDACTED}"),
        (f'{{"Authorization": "Basic {LETTERS}"}}', f'{{"Authorization": "Basic {REDACTED}"}}'),
        (f"KEY_sk-{LETTERS}", f"KEY_{REDACTED}"),
        (f"key:\\nsk-{LETTERS}", f"key:\\n{REDACTED}"),
        (f"\\tghp_{LETTERS}", f"\\t{REDACTED}"),
        (f"\\rsk-{LETTERS}", f"\\r{REDACTED}"),
        (f"a%20sk-{LETTERS}", f"a%20{REDACTED}"),
        (f"x%3Dghp_{LETTERS}", f"x%3D{REDACTED}"),
        (f"\\nBearer {LETTERS}", f"\\nBearer {REDACTED}"),
        (f"\\nAuthorization: Basic {LETTERS}", f"\\nAuthorization: Basic {REDACTED}"),
        (f"API_TOKEN=Bearer {LETTERS}", f"API_TOKEN=Bearer {REDACTED}"),
        (f"x-access-token: Basic {LETTERS}", f"x-access-token: Basic {REDACTED}"),
        ("passphrase: " + "hunter2hunter2", f"passphrase: {REDACTED}"),
        ("PWD=" + "hunter2hunter2", f"PWD={REDACTED}"),
        ("password=" + "ab,cdEF12345678", f"password={REDACTED}"),
        ('password="' + 'two words" and more', f'password="{REDACTED}" and more'),
        ('{"password": "' + 'ab\\"cdef12"}', f'{{"password": "{REDACTED}"}}'),
        ('{\\"password\\": \\"' + 'hunter2\\"}', f'{{\\"password\\": \\"{REDACTED}\\"}}'),
        ("postgresql://app:" + "pass1@db/x", f"postgresql://app:{REDACTED}@db/x"),
        ("postgresql://app:" + "p@ss1234word@db/x", f"postgresql://app:{REDACTED}@db/x"),
    ],
)
def test_the_name_of_a_secret_stays(text: str, expected: str) -> None:
    assert scrub(text) == expected
    assert scrub(expected) == expected  # a second time changes nothing


@pytest.mark.parametrize(
    "text",
    [
        "How do I reset my password?",
        "The token bucket algorithm limits requests",
        "Write to asha@example.test about https://example.test:8080/a",
        "a task-runner-with-a-very-long-name",
        "Basic authentication sends a password",
        "fb65714a-dde1-4f09-94ea-006e23d804f6",
    ],
)
def test_normal_text_stays(text: str) -> None:
    assert scrub(text) == text


@pytest.mark.parametrize(
    "piece",
    [
        "a",
        "sk-",
        "eyJ",
        "eyJ-",
        "eyJaaaaaaaaaaa.",
        "token",
        "token=",
        'token="',
        'token="\\',
        "://",
        "://a:",
        "://a:@",
        BEGIN,
    ],
)
def test_hostile_text_does_not_keep_the_server_busy(piece: str) -> None:
    started_at = time.perf_counter()
    scrub(piece * (200_000 // len(piece)))
    assert time.perf_counter() - started_at < 2
