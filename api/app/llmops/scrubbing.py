"""Removes secrets from text before it is stored in a trace or log.

This finds common formats, not every secret. So it is a second safety net, and never a reason to
store text that we would not store otherwise.
"""

import re

REDACTED = "[secret removed]"

# Every repetition has an upper limit. Otherwise a long, hostile text could keep the server busy.
WHOLE_SECRETS = re.compile(
    r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)"
    r"|\b(?:sk|rk)[-_][\w-]{16,300}"  # Anthropic, OpenAI, Langfuse, Stripe
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"  # AWS
    r"|\bAIza[\w-]{30,50}"  # Google
    r"|\bgh[opsur]_\w{20,300}|\bgithub_pat_\w{20,300}"  # GitHub
    r"|\bxox[a-z]-[\w-]{10,300}"  # Slack
    r"|\beyJ[\w-]{10,2000}\.[\w-]{10,4000}\.[\w-]{5,2000}",  # signed tokens (JWT)
    re.DOTALL,
)
# Here the beginning stays, because it says what was removed: "password=[secret removed]".
NAMED_SECRETS = re.compile(
    r"((?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[\w-]{0,20}"
    r"[\"']?\s{0,3}[:=]\s{0,3}[\"']?)[^\s\"',;]{6,500}"
    r"|(\bBearer\s{1,3})[\w.~+/=-]{16,4000}",
    re.IGNORECASE,
)
URL_PASSWORDS = re.compile(r"(://[^\s/:@]{0,100}:)[^\s/@]{1,200}(?=@)")


def scrub(text: str) -> str:
    text = WHOLE_SECRETS.sub(REDACTED, text)
    text = NAMED_SECRETS.sub(lambda match: f"{match[1] or match[2]}{REDACTED}", text)
    return URL_PASSWORDS.sub(rf"\g<1>{REDACTED}", text)
