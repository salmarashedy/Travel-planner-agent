import logging
import re

# provider keys travel in URLs (Geoapify) and headers (LiteAPI)
SECRET = re.compile(r"((?:api[-_]?key|x-api-key)[\"']?\s*[=:]\s*[\"']?)[^&\s\"',}]+", re.IGNORECASE)

# these log every request URL at INFO, key included
NOISY_LOGGERS = ("httpx", "httpx2", "httpcore", "httpcore2")


def redact(text: str) -> str:
    return SECRET.sub(r"\1***", text)


class RedactingFormatter(logging.Formatter):
    """Hides API keys anywhere in a log line, tracebacks included."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), handlers=[handler])
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
