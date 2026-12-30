"""Parse textual counts separately from Telegram and external services."""

import re


# Accept exact thousands groups only. A line break is never a group separator.
_COUNT = re.compile(
    r"(?<!\d)([0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)"
    r"\s*(?:канал|подпис|участн|человек)",
    re.IGNORECASE,
)


def parse_participant_count(text):
    match = _COUNT.search(text or "")
    if not match:
        return 0
    digits = "".join(match.group(1).split())
    return int(digits) if len(digits) <= 18 else 0
