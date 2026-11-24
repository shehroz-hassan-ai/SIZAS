import re
from collections.abc import Mapping

SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|client[_-]?secret|password|access[_-]?token|refresh[_-]?token"
    r"|database[_-]?url|connection[_-]?string|dsn)"
    r"(\s*[:=]\s*)(['\"]?)([^'\"\s,;]+)"
)
SENSITIVE_AUTHORIZATION = re.compile(
    r"(?i)\b(authorization)(\s*[:=]\s*)(bearer\s+)?([^\s,;]+)"
)
PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
DATABASE_URI = re.compile(
    r"(?i)\b(?:postgres(?:ql)?(?:\+[a-z0-9]+)?|mysql(?:\+[a-z0-9]+)?|"
    r"mongodb(?:\+srv)?|redis)://[^\s\"'<>),;]+"
)
KNOWN_SECRET_TOKEN = re.compile(
    r"\b(?:AIza[0-9A-Za-z_-]{30,}|GOCSPX-[0-9A-Za-z_-]{20,}|"
    r"AKIA[0-9A-Z]{16}|gh[pousr]_[0-9A-Za-z]{20,}|"
    r"github_pat_[0-9A-Za-z_]{20,})\b"
)
SENSITIVE_KEY = re.compile(
    r"(?i)(api[_-]?key|secret|password|token|authorization|database[_-]?url"
    r"|connection[_-]?string|\bdsn\b)"
)
REDACTED = "[REDACTED]"


def redact_text(value: str) -> str:
    redacted = SENSITIVE_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{match.group(3)}{REDACTED}",
        value,
    )
    redacted = PRIVATE_KEY_BLOCK.sub("[REDACTED PRIVATE KEY]", redacted)
    redacted = DATABASE_URI.sub("[REDACTED DATABASE URI]", redacted)
    redacted = KNOWN_SECRET_TOKEN.sub("[REDACTED]", redacted)
    return SENSITIVE_AUTHORIZATION.sub(
        lambda match: (
            f"{match.group(1)}{match.group(2)}{match.group(3)}{REDACTED}"
        ),
        redacted,
    )


def redact_data(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if SENSITIVE_KEY.search(str(key)) else redact_data(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return [redact_data(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
