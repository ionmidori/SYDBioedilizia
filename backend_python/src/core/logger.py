import io
import json
import logging
import math
import os
import re
import sys
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from logging.handlers import RotatingFileHandler

from src.core.config import settings
from src.core.context import get_request_id, get_session_ref, get_user_id

# PII redaction patterns
# Email: possessive repetitions, and a match starts only where a run of email characters starts,
# so the time stays proportional to the text. Same care for any pattern added here. The last group
# takes what is joined to the address (another address: "a@b.it+c@d.it"), not a final full stop.
_EMAIL_RE = re.compile(r'(?<![\w.+-])[\w.+-]++@[\w-]++(?:\.[\w-]++)++(?:[.+]++[\w-][\w.+-]*+)?')
_PHONE_RE = re.compile(r'\+?[\d\s\-()]{7,20}')
_JWT_RE = re.compile(r'Bearer\s+[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+')
# Project and session ids are UUIDs (for a guest, a bearer token).
_UUID_RE = re.compile(r'\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b')

# Longest text written for a message or a traceback: its first and its last half are kept.
MAX_LOG_TEXT = 32_000
# What a cut can leave of an email, a token (with its "Bearer") or a phone number.
_CUT_EDGE_RE = re.compile(r'[\w.+@-]*[\d\s()+-]*(?:Bearer\s+)?[\w.+@-]*')


def _drop_cut_start(text: str) -> str:
    match = _CUT_EDGE_RE.match(text)
    return text[match.end():] if match else text


def clip_start(text: str, limit: int) -> str:
    """The first `limit` characters, without the word the cut would leave in half: a piece of
    an email or of a token would no longer be recognised, and redacted."""
    if len(text) <= limit:
        return text
    return _drop_cut_start(text[:limit][::-1])[::-1] + '…'


def _clip_middle(text: str) -> str:
    """Start and end of a long text: a traceback says what failed on its last lines."""
    if len(text) <= MAX_LOG_TEXT:
        return text
    half = MAX_LOG_TEXT // 2
    return f"{clip_start(text, half)}[{len(text)} chars, cut]…{_drop_cut_start(text[-half:])}"


def _mask_ids(text: str) -> str:
    """Replace project/session ids with a placeholder (before the phone pattern can split them)."""
    return _UUID_RE.sub('[ID]', text)


def _redact(text: str, *, phones: bool = True) -> str:
    """Replace PII patterns with safe placeholders, in a text of bounded length."""
    text = _mask_ids(_clip_middle(text))
    text = _EMAIL_RE.sub('[EMAIL]', text)
    text = _JWT_RE.sub('Bearer [TOKEN]', text)  # before the phone pattern can split it
    return _PHONE_RE.sub('[PHONE]', text) if phones else text


# Extra fields that hold ids (trace_id, quote_number, actor_uid, skus, file_path, ...): the phone
# pattern would take their digits for a phone number. The other patterns still apply.
_ID_FIELD_RE = re.compile(
    r'(?:^|_)(?:ids?|uid|skus?|path)$'
    r'|^(?:quote_number|reference|claimed_by|section_key|sections|header_hex)$'
)
_MAX_EXTRA_DEPTH = 6


def _clean(value: object, field: str, depth: int = 0) -> object:
    """An extra value ready for JSON: texts redacted at any depth, numbers as they are."""
    if value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)  # NaN and Infinity are not JSON
    if isinstance(value, str):
        return _redact(value, phones=not _ID_FIELD_RE.search(field))
    if isinstance(value, (Decimal, date)):
        return str(value)
    if depth >= _MAX_EXTRA_DEPTH:
        return '…'
    if isinstance(value, Mapping):
        return {_redact(str(k)): _clean(v, str(k), depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(v, field, depth + 1) for v in value]
    return _redact(str(value))


def _clean_extra(value: object, field: str) -> object:
    """`_clean`, with a bound on the whole value: a large container becomes the start of its JSON."""
    cleaned = _clean(value, field)
    if isinstance(cleaned, (dict, list)):
        text = json.dumps(cleaned, ensure_ascii=False)
        if len(text) > MAX_LOG_TEXT:
            return clip_start(text, MAX_LOG_TEXT)
    return cleaned


class JsonFormatter(logging.Formatter):
    """
    Formatter that outputs JSON strings with context variables.
    Essential for centralized logging systems (ELK, Datadog, etc).
    PII (emails, phones, tokens) is redacted before writing.
    """
    # Fields injected by stdlib logging — never merge into the JSON body
    _STDLIB_ATTRS = frozenset({
        "name", "msg", "args", "created", "relativeCreated", "exc_info",
        "exc_text", "stack_info", "lineno", "funcName", "levelno", "levelname",
        "pathname", "filename", "module", "thread", "threadName", "process",
        "processName", "msecs", "message", "taskName",
    })

    # Ids of a project or a session: never written as fields (a guest id is a token and not always
    # a UUID, which the mask would not see). The line carries `session_ref` instead.
    _ID_ATTRS = frozenset({"session_id", "project_id"})

    def format(self, record):
        message = _redact(record.getMessage())
        log_record: dict[str, object] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            # Cloud Logging reads `severity` (not `level`): alerts and Error Reporting need it.
            "severity": record.levelname,
            "logger": record.name,
            "message": message,
            "request_id": get_request_id(),
            "user_id": _mask_ids(get_user_id() or "anonymous"),
        }
        # One conversation across requests: a hash of the session id, never the id.
        if session := get_session_ref():
            log_record["session_ref"] = session

        # Merge ALL extra fields (method, path, status_code, duration_ms, span, etc.)
        for key, value in record.__dict__.items():
            if key not in self._STDLIB_ATTRS and key not in self._ID_ATTRS and key not in log_record:
                log_record[key] = _clean_extra(value, key)

        # Handle Exception info (redact tracebacks too)
        if record.exc_info:
            log_record["exception"] = _redact(self.formatException(record.exc_info))

        # Every value is already clean. Never redact the line itself: the patterns would change
        # numbers, dates and the request id (a UUID, needed to follow a request).
        return json.dumps(log_record)

class MaskedFormatter(logging.Formatter):
    """Human-readable console formatter (dev) that masks ids like the JSON one."""

    def format(self, record: logging.LogRecord) -> str:
        return _mask_ids(super().format(record))


class AccessLogIdFilter(logging.Filter):
    """uvicorn access lines carry the URL path (/api/projects/<id>/...): mask the ids in it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_mask_ids(a) if isinstance(a, str) else a for a in record.args)
        return True


def install_access_log_filter() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, AccessLogIdFilter) for f in access.filters):
        access.addFilter(AccessLogIdFilter())


def setup_logging():
    """
    Configures the root logger with File (JSON) and Console (Human) handlers.
    Called once at application startup.
    """
    # 2. Console Handler (Human Readable)
    # Force UTF-8 on Windows to support emoji in log messages (cp1252 can't encode them)
    if sys.platform == "win32" and isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    console_handler = logging.StreamHandler(sys.stdout)
    if settings.ENV == "production":
         # Use JSON in production console too
         console_handler.setFormatter(JsonFormatter(datefmt='%H:%M:%S'))
    else:
         # Pretty print in dev
         console_handler.setFormatter(MaskedFormatter(
            '%(asctime)s | %(levelname)-8s | [%(name)s] %(message)s',
            datefmt='%H:%M:%S'
        ))

    # 3. Root Logger Config
    # Production (Cloud Run) collects stdout into Cloud Logging: the JSON console
    # handler is enough. The rotating file inside the container was a second,
    # synchronous write of every log line on the event loop that nobody reads.
    handlers: list[logging.Handler] = [console_handler]
    if settings.ENV != "production":
        # 1. JSON File Handler (Machine Readable) — local debugging only
        file_handler = RotatingFileHandler(
            os.path.join(os.getcwd(), "server_debug.log"),
            maxBytes=5 * 1024 * 1024,  # 5 MB
            backupCount=3,
            encoding='utf-8'
        )
        file_handler.setFormatter(JsonFormatter(datefmt='%Y-%m-%d %H:%M:%S'))
        handlers.insert(0, file_handler)
    logging.basicConfig(
        level=logging.INFO, # Force INFO as baseline
        handlers=handlers,
        force=True
    )

    # Silence noisy libs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("google").setLevel(logging.WARNING)
    install_access_log_filter()

def get_logger(name: str) -> logging.Logger:
    """Get a standard logger instance."""
    return logging.getLogger(name)
