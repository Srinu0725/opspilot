"""Safe service identifiers for local fixture-backed providers."""
import re

_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")


def validate_service_name(service: str) -> str:
    service = service.strip()
    if not _PATTERN.fullmatch(service) or service.endswith("."):
        raise ValueError("Service must be 1–100 letters, digits, dots, underscores or hyphens, starting with a letter or digit and not ending in a dot.")
    return service
