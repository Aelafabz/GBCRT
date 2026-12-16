import hashlib
import hmac
import json
import secrets
import time
from typing import Optional
from urllib.parse import parse_qsl

from fastapi import Header, HTTPException, Request

import app.config as config

ADMIN_SESSION_COOKIE_NAME = "gibi_admin_session"


def verify_telegram_webapp_data(init_data: str) -> dict:
    if not init_data:
        raise HTTPException(status_code=401, detail="Missing Telegram initData header")

    try:
        parsed_data = dict(parse_qsl(init_data, strict_parsing=True))
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed initData string")

    if "hash" not in parsed_data:
        raise HTTPException(status_code=401, detail="Missing signature hash")

    received_hash = parsed_data.pop("hash")

    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(parsed_data.items())
    )

    secret_key = hmac.new(
        key=b"WebAppData",
        msg=config.BOT_TOKEN.encode("utf-8"),
        digestmod=hashlib.sha256
    ).digest()

    calculated_hash = hmac.new(
        key=secret_key,
        msg=data_check_string.encode("utf-8"),
        digestmod=hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise HTTPException(status_code=403, detail="Invalid Telegram WebApp signature")

    auth_date = parsed_data.get("auth_date", "")
    if not auth_date.isdigit() or time.time() - int(auth_date) > 86400:
        raise HTTPException(status_code=401, detail="Session expired. Reopen from Telegram.")

    user_data = json.loads(parsed_data.get("user", "{}"))
    if not user_data.get("id"):
        raise HTTPException(status_code=400, detail="User ID missing in initData payload")

    return user_data


async def get_current_user(x_telegram_init_data: str = Header(...)) -> dict:
    return verify_telegram_webapp_data(x_telegram_init_data)


def create_admin_session_token(ttl_seconds: int = 43200) -> str:
    """Creates an HMAC-SHA256 signed admin session token with expiration."""
    exp = int(time.time()) + ttl_seconds
    nonce = secrets.token_hex(16)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(
        config.ADMIN_SESSION_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{sig}"


def verify_admin_session_token(token: Optional[str]) -> bool:
    if not token or "." not in token:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, provided_sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{exp_str}.{nonce}"
    expected_sig = hmac.new(
        config.ADMIN_SESSION_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected_sig, provided_sig)


def _extract_token(request: Request, alt_header: str) -> str:
    auth_hdr = request.headers.get("Authorization", "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return request.headers.get(alt_header, "").strip()


async def require_admin(request: Request) -> str:
    """
    Authenticates admin dashboard / API callers via signed HttpOnly session cookie
    or Bearer / X-Admin-Token header matching ADMIN_API_TOKEN.
    """
    cookie_token = request.cookies.get(ADMIN_SESSION_COOKIE_NAME)
    if verify_admin_session_token(cookie_token):
        return "admin_session"

    header_token = _extract_token(request, "X-Admin-Token")
    if header_token and config.ADMIN_API_TOKEN and hmac.compare_digest(header_token, config.ADMIN_API_TOKEN):
        return "admin_token"

    raise HTTPException(status_code=401, detail="Admin authentication required.")


async def require_mobile_or_webhook_auth(request: Request) -> str:
    """
    Authenticates Telebirr forwarder webhook and mobile complaints requests via
    X-API-KEY / Authorization Bearer token (matching TELEBIRR_API_KEY or ADMIN_API_TOKEN)
    or an active admin session cookie.
    """
    header_token = _extract_token(request, "X-API-KEY")
    if header_token:
        if config.TELEBIRR_API_KEY and hmac.compare_digest(header_token, config.TELEBIRR_API_KEY):
            return "mobile_api_key"
        if config.ADMIN_API_TOKEN and hmac.compare_digest(header_token, config.ADMIN_API_TOKEN):
            return "admin_token"

    cookie_token = request.cookies.get(ADMIN_SESSION_COOKIE_NAME)
    if verify_admin_session_token(cookie_token):
        return "admin_session"

    raise HTTPException(status_code=401, detail="Valid API key or authentication required.")
