"""The text of every email we send.

It never contains names that somebody typed, such as the one of an organization. Anybody can sign
up, and could use such a name to send their own text to strangers.

The secret of a link comes after the #. Browsers do not send that part to any server, so it does
not end up in access logs.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    subject: str
    text: str
    link: str  # also part of the text


def confirm_signup(public_url: str, token: str) -> Message:
    link = f"{public_url}/signup/confirm#{token}"
    return Message(
        "Confirm your email address",
        "Somebody signed up with this email address. If it was you, open this link within "
        f"24 hours and enter the password you chose:\n\n{link}\n\n"
        "If it was not you, ignore this email. No account is created.\n",
        link,
    )


def confirm_join_request(public_url: str, token: str) -> Message:
    link = f"{public_url}/join/confirm#{token}"
    return Message(
        "Confirm your email address",
        "Somebody asked to join an organization with this email address. If it was you, open "
        f"this link and enter the password you chose:\n\n{link}\n\n"
        "After that, somebody in the organization has to approve. If it was not you, ignore this "
        "email.\n",
        link,
    )


def invite(public_url: str, token: str, invited_by: str) -> Message:
    """invited_by is an email address that its owner has confirmed."""
    link = f"{public_url}/invite#{token}"
    return Message(
        "You are invited to join an organization",
        f"{invited_by} invited you to join their organization. Open this link within 7 days to "
        f"accept:\n\n{link}\n\n"
        "If you do not know this person, ignore this email.\n",
        link,
    )
