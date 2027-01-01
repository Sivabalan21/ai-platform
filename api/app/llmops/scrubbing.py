"""Removes secrets from text before it is stored in a trace or log.

This finds common formats, not every secret. So it is a second safety net, and never a reason to
store text that we would not store otherwise.
"""

import re

REDACTED = "[secret removed]"

# Not in the middle of a word, but "KEY_sk-..." counts. JSON and URLs can write a line break or a
# space as \n or %20, and that letter or digit is not part of a word either.
START = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{2}))"

# Every repetition has an upper limit, or is never tried twice ("++" and "*+"). Otherwise a long,
# hostile text could keep the server busy.
WHOLE_SECRETS = re.compile(
    r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----.*?"
    r"(?:-----END [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----|\Z)"
    rf"|{START}(?:"
    r"(?:sk|rk)[-_][\w-]{16,300}"  # Anthropic, OpenAI, Langfuse, Stripe
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"  # AWS
    r"|AIza[\w-]{30,50}|GOCSPX-[\w-]{20,300}|ya29\.[\w-]{20,2000}"  # Google
    r"|gh[opsur]_\w{20,300}|github_pat_\w{20,300}|glpat-[\w-]{20,300}"  # GitHub, GitLab
    r"|hf_[A-Za-z0-9]{20,300}|npm_[A-Za-z0-9]{20,300}"  # Hugging Face, npm
    r"|xox[a-z]-[\w-]{10,300}"  # Slack
    r"|eyJ[\w-]{10,2000}\.[\w-]{10,}+(?:\.[\w-]*+)?"  # signed tokens (JWT)
    r")",
    re.DOTALL,
)
# Here the beginning stays, because it says what was removed: "password=[secret removed]".
NAME = (
    r"(?:password|passwd|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key)[\w-]{0,20}"
    r"\\{0,3}[\"']?\s{0,3}[:=]\s{0,3}"
)
NOT_YET_REMOVED = rf"(?!{re.escape(REDACTED)})"
# Up to the same quote that opened it. Inside JSON in JSON, that quote is \".
QUOTED_SECRETS = re.compile(
    rf"({NAME}(\\{{0,3}}[\"'])){NOT_YET_REMOVED}(?:(?!\2)(?:\\.|[^\\\n])){{6,2000}}",
    re.IGNORECASE,
)
NAMED_SECRETS = re.compile(
    rf"({NAME}(?:(?:Bearer|Basic)\s{{1,3}})?+){NOT_YET_REMOVED}[^\s\"';]{{6,500}}"
    rf"|({START}Bearer\s{{1,3}})[\w.~+/=-]{{16,4000}}"
    rf"|({START}Authorization\\{{0,3}}[\"']?\s{{0,3}}[:=]\s{{0,3}}\\{{0,3}}[\"']?Basic\s{{1,3}})"
    r"[\w+/=-]{4,4000}",
    re.IGNORECASE,
)
# Up to the last @, because a password can contain one too.
URL_PASSWORDS = re.compile(r"(://[^\s/:@]{0,100}:)[^\s/\"]{1,200}(?=@)")


def scrub(text: str) -> str:
    text = WHOLE_SECRETS.sub(REDACTED, text)
    text = QUOTED_SECRETS.sub(rf"\g<1>{REDACTED}", text)
    text = NAMED_SECRETS.sub(lambda match: f"{match[1] or match[2] or match[3]}{REDACTED}", text)
    return URL_PASSWORDS.sub(rf"\g<1>{REDACTED}", text)
