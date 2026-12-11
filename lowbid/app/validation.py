import html
import re
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

# In-memory rate-limit fallback when Redis is unavailable
_MEMORY_RATE_LIMITS: Dict[str, float] = {}
_MEMORY_RATE_COUNTERS: Dict[str, tuple[int, float]] = {}

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_NAME_RE = re.compile(r"^[\w\s.\-']{2,100}$", re.UNICODE)
_TX_ID_RE = re.compile(r"^[A-Z0-9_-]{4,40}$")
_SQL_SUSPICIOUS_RE = re.compile(
    r"(\b(UNION\s+SELECT|DROP\s+TABLE|DELETE\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET)\b|--|;)",
    re.IGNORECASE,
)


def sanitize_text(value: Optional[str], max_len: int = 500, allow_newlines: bool = False) -> str:
    """Strips control chars, HTML tags, and excessive whitespace."""
    if not value:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub("", str(value))
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = cleaned.replace("<", "").replace(">", "")
    if not allow_newlines:
        cleaned = " ".join(cleaned.split())
    else:
        lines = [" ".join(line.split()) for line in cleaned.splitlines()]
        cleaned = "\n".join(line for line in lines if line)
    return cleaned.strip()[:max_len]


def validate_full_name(name: Optional[str]) -> str:
    """Validates and normalizes a bidder's registered full name."""
    cleaned = sanitize_text(name, max_len=100, allow_newlines=False)
    if len(cleaned) < 2:
        raise ValueError("Name must be at least 2 characters long.")
    if cleaned.isdigit():
        raise ValueError("Name cannot consist of digits only.")
    if _SQL_SUSPICIOUS_RE.search(cleaned):
        raise ValueError("Name contains disallowed characters.")
    if not _NAME_RE.match(cleaned):
        raise ValueError("Name may only contain letters, spaces, dots, hyphens, or apostrophes.")
    return cleaned


def validate_ethiopian_phone(phone: Optional[str]) -> str:
    """
    Validates Ethiopian Telebirr mobile phone numbers and normalizes to 09XXXXXXXX / 07XXXXXXXX.
    Accepts: 09XXXXXXXX, 07XXXXXXXX, +2519XXXXXXXX, 2519XXXXXXXX, 9XXXXXXXX, 7XXXXXXXX.
    """
    if not phone:
        raise ValueError("Phone number is required.")
    raw = str(phone).strip()
    digits = re.sub(r"[\s\-().+]", "", raw)
    if not digits.isdigit():
        raise ValueError("Phone number must contain digits only.")

    if digits.startswith("251") and len(digits) == 12:
        local = "0" + digits[3:]
    elif digits.startswith("0") and len(digits) == 10:
        local = digits
    elif len(digits) == 9 and digits[0] in ("9", "7"):
        local = "0" + digits
    else:
        raise ValueError("Enter a valid Ethiopian phone number (e.g. 0911223344 or +251911223344).")

    if len(local) != 10 or local[:2] not in ("09", "07"):
        raise ValueError("Phone number must start with 09 or 07 (10 digits).")
    return local


def validate_tx_id(tx_id: Optional[str]) -> Optional[str]:
    """Validates and normalizes a Telebirr transaction reference ID."""
    if tx_id is None:
        return None
    cleaned = sanitize_text(tx_id, max_len=40).upper().replace(" ", "")
    if not cleaned:
        return None
    if not _TX_ID_RE.match(cleaned):
        raise ValueError("Transaction ID must be 4-40 alphanumeric characters (hyphens/underscores allowed).")
    return cleaned


def validate_bid_amount(amount: Any) -> Decimal:
    """Validates a positive bid amount with at most 2 decimal places."""
    try:
        dec = Decimal(str(amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Bid amount must be a valid number.")
    if not dec.is_finite() or dec <= Decimal("0.00"):
        raise ValueError("Bid amount must be greater than 0.00 ETB.")
    if dec > Decimal("10000000.00"):
        raise ValueError("Bid amount exceeds the maximum allowed limit.")
    return dec


def validate_complaint_notes(notes: Optional[str]) -> str:
    """Validates and sanitizes user complaint text."""
    cleaned = sanitize_text(notes, max_len=1000, allow_newlines=True)
    if len(cleaned) < 5:
        raise ValueError("Complaint description must be at least 5 characters long.")
    if _SQL_SUSPICIOUS_RE.search(cleaned):
        raise ValueError("Complaint contains disallowed syntax.")
    return cleaned


def is_user_registered(user_row: Optional[dict]) -> bool:
    """Returns True if the user has both a valid registered name and phone number."""
    if not user_row:
        return False
    name = (user_row.get("telebirr_name") or "").strip()
    phone = (user_row.get("telebirr_phone") or "").strip()
    return len(name) >= 2 and len(phone) >= 9


async def check_rate_limit(redis_client, key: str, ttl_seconds: int = 2) -> bool:
    """
    Returns True if allowed, False if rate-limited.
    Uses Redis when available and falls back to an in-memory TTL store.
    """
    if redis_client is not None:
        try:
            exists = await redis_client.exists(key)
            if exists:
                return False
            await redis_client.set(key, "1", ex=ttl_seconds)
            return True
        except Exception:
            pass

    now = time.monotonic()
    # Prune expired entries occasionally
    if len(_MEMORY_RATE_LIMITS) > 500:
        expired = [k for k, v in _MEMORY_RATE_LIMITS.items() if v <= now]
        for k in expired:
            _MEMORY_RATE_LIMITS.pop(k, None)
    expires_at = _MEMORY_RATE_LIMITS.get(key, 0.0)
    if expires_at > now:
        return False
    _MEMORY_RATE_LIMITS[key] = now + ttl_seconds
    return True


async def check_rate_limit_quota(
    redis_client,
    key: str,
    max_attempts: int = 5,
    window_seconds: int = 60,
) -> bool:
    """Sliding/fixed window quota rate limiter (e.g. max 5 login attempts per minute)."""
    if redis_client is not None:
        try:
            count = await redis_client.incr(key)
            if count == 1:
                await redis_client.expire(key, window_seconds)
            return count <= max_attempts
        except Exception:
            pass

    now = time.monotonic()
    if len(_MEMORY_RATE_COUNTERS) > 500:
        expired = [k for k, (_, exp) in _MEMORY_RATE_COUNTERS.items() if exp <= now]
        for k in expired:
            _MEMORY_RATE_COUNTERS.pop(k, None)

    count, expires_at = _MEMORY_RATE_COUNTERS.get(key, (0, 0.0))
    if expires_at <= now:
        _MEMORY_RATE_COUNTERS[key] = (1, now + window_seconds)
        return True
    new_count = count + 1
    _MEMORY_RATE_COUNTERS[key] = (new_count, expires_at)
    return new_count <= max_attempts
