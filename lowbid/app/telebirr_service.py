import base64
import hashlib
import json
import os
import socket
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import (
    TELEBIRR_ENCRYPTION_KEY,
    URL_SYNC_KEY,
    PRIVATE_URL_CHANNEL_ID,
    URL_BROADCAST_BOT_TOKEN,
    get_public_base_url,
    set_runtime_public_urls,
)
from app.bot import bot
from app.activity_service import log_activity, log_activity_standalone

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

logger = logging.getLogger("telebirr_service")

DEFAULT_ENCRYPTION_KEY = TELEBIRR_ENCRYPTION_KEY

# In-memory channel status
CHANNEL_STATE = {
    "active_channel": "local_network",  # 'local_network', 'emulator', 'production'
    "custom_production_url": "",
    "encryption_enabled": True,
    "encryption_key": DEFAULT_ENCRYPTION_KEY,
    "private_url_channel_id": PRIVATE_URL_CHANNEL_ID,
    "last_url_broadcast": None,
    "last_broadcast_url": None,
    "last_phone_contact": None,
    "last_phone_device": None,
}


def get_local_ip() -> str:
    """Detects local LAN IP address for phone APK connection."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def get_channel_info() -> dict:
    local_ip = get_local_ip()
    port = 8000
    channels = {
        "local_network": {
            "name": "Local Network (Wi-Fi / LAN)",
            "url": f"http://{local_ip}:{port}/api/telebirr/webhook",
            "description": "For physical Android phones connected to the same Wi-Fi network.",
            "recommended": True
        },
        "emulator": {
            "name": "Android Emulator Loopback",
            "url": f"http://10.0.2.2:{port}/api/telebirr/webhook",
            "description": "For testing inside Android Studio virtual device emulator."
        },
        "production": {
            "name": "Production Server / Public Domain",
            "url": (
                CHANNEL_STATE["custom_production_url"]
                or (
                    f"{get_public_base_url()}/api/telebirr/webhook"
                    if get_public_base_url().startswith("https://")
                    and "your-domain.com" not in get_public_base_url()
                    else "https://yourdomain.com/api/telebirr/webhook"
                )
            ),
            "description": "For public cloud deployments using domain or reverse proxy."
        }
    }
    active_key = CHANNEL_STATE["active_channel"]
    active_url = channels[active_key]["url"]
    enc_key = CHANNEL_STATE["encryption_key"] or ""
    return {
        "active_channel": active_key,
        "active_url": active_url,
        "encryption_enabled": CHANNEL_STATE["encryption_enabled"],
        "encryption_key_configured": bool(enc_key),
        "encryption_key_hint": f"••••{enc_key[-4:]}" if len(enc_key) >= 4 else ("Configured" if enc_key else "Not set"),
        "private_url_channel_id": CHANNEL_STATE["private_url_channel_id"],
        "broadcast_configured": bool(CHANNEL_STATE["private_url_channel_id"] and URL_BROADCAST_BOT_TOKEN),
        "last_url_broadcast": CHANNEL_STATE["last_url_broadcast"],
        "last_broadcast_url": CHANNEL_STATE["last_broadcast_url"],
        "local_ip": local_ip,
        "channels": channels,
        "last_phone_contact": CHANNEL_STATE["last_phone_contact"],
        "last_phone_device": CHANNEL_STATE["last_phone_device"]
    }


def set_channel_config(
    channel: str,
    production_url: str = None,
    encryption_key: str = None,
    encryption_enabled: bool = None,
    public_base_url: str = None,
    private_url_channel_id: Optional[int] = None,
):
    if channel in ("local_network", "emulator", "production"):
        CHANNEL_STATE["active_channel"] = channel
    if production_url is not None:
        CHANNEL_STATE["custom_production_url"] = production_url.strip()
        if not public_base_url and production_url.strip().endswith("/api/telebirr/webhook"):
            public_base_url = production_url.strip()[: -len("/api/telebirr/webhook")]
    if public_base_url:
        set_runtime_public_urls(public_base_url=public_base_url)
    if encryption_key is not None:
        CHANNEL_STATE["encryption_key"] = encryption_key.strip()
    if encryption_enabled is not None:
        CHANNEL_STATE["encryption_enabled"] = encryption_enabled
    if private_url_channel_id is not None:
        CHANNEL_STATE["private_url_channel_id"] = int(private_url_channel_id)


def encrypt_envelope(payload: dict, key_str: str) -> dict:
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("cryptography module is not installed on server.")
    key = derive_aes_key(key_str)
    aesgcm = AESGCM(key)
    iv = os.urandom(12)
    plaintext = json.dumps(payload).encode("utf-8")
    ciphertext = aesgcm.encrypt(iv, plaintext, None)
    return {
        "algorithm": "AES-256-GCM",
        "iv": base64.b64encode(iv).decode("utf-8"),
        "ciphertext": base64.b64encode(ciphertext).decode("utf-8"),
    }


async def broadcast_url_to_private_channel(
    public_base_url: Optional[str] = None,
    webhook_url: Optional[str] = None,
) -> dict:
    """
    Encrypts and broadcasts the latest server URL to the private Telegram URL channel,
    and pins the message so the mobile forwarder app can fetch it via getChat.
    """
    channel_id = CHANNEL_STATE.get("private_url_channel_id") or PRIVATE_URL_CHANNEL_ID
    bot_token = URL_BROADCAST_BOT_TOKEN
    info = get_channel_info()
    resolved_webhook = (webhook_url or info["active_url"]).strip()
    resolved_base = (public_base_url or get_public_base_url()).strip().rstrip("/")
    now_iso = datetime.now(timezone.utc).isoformat()

    if not channel_id or not bot_token:
        return {
            "broadcasted": False,
            "reason": "Private URL channel ID or Bot Token is not configured.",
            "webhook_url": resolved_webhook,
        }

    payload = {
        "event": "server_url_update",
        "public_base_url": resolved_base,
        "webhook_url": resolved_webhook,
        "timestamp": now_iso,
    }
    envelope = encrypt_envelope(payload, URL_SYNC_KEY)
    message_text = "#GIBI_URL_SYNC\n" + json.dumps(envelope, separators=(",", ":"))

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            send_resp = await client.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={
                    "chat_id": channel_id,
                    "text": message_text,
                    "disable_notification": True,
                },
            )
            send_data = send_resp.json()
            if not send_data.get("ok"):
                return {
                    "broadcasted": False,
                    "reason": send_data.get("description", "Telegram sendMessage failed"),
                }
            msg_id = send_data["result"]["message_id"]
            await client.post(
                f"https://api.telegram.org/bot{bot_token}/pinChatMessage",
                json={
                    "chat_id": channel_id,
                    "message_id": msg_id,
                    "disable_notification": True,
                },
            )
        CHANNEL_STATE["last_url_broadcast"] = now_iso
        CHANNEL_STATE["last_broadcast_url"] = resolved_webhook
        await log_activity_standalone(
            event_type="tunnel_url_changed",
            actor="system",
            summary=f"Broadcasted server URL to private channel: {resolved_webhook}",
            details={"webhook_url": resolved_webhook, "public_base_url": resolved_base, "channel_id": channel_id},
        )
        return {
            "broadcasted": True,
            "webhook_url": resolved_webhook,
            "public_base_url": resolved_base,
            "channel_id": channel_id,
            "timestamp": now_iso,
        }
    except Exception as exc:
        logger.warning(f"Private URL channel broadcast failed: {exc}")
        return {"broadcasted": False, "reason": str(exc)}


def derive_aes_key(key_input: str) -> bytes:
    key_input = key_input.strip()
    try:
        decoded = base64.b64decode(key_input)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    return hashlib.sha256(key_input.encode("utf-8")).digest()


def decrypt_envelope(envelope: dict, key_str: str) -> dict:
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("cryptography module is not installed on server.")
    iv = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["ciphertext"])
    key = derive_aes_key(key_str)
    aesgcm = AESGCM(key)
    decrypted_bytes = aesgcm.decrypt(iv, ciphertext, None)
    return json.loads(decrypted_bytes.decode("utf-8"))


def normalize_phone(phone: Optional[str]) -> str:
    if not phone:
        return ""
    # Strip spaces, dashes, plus signs
    digits = "".join(ch for ch in phone if ch.isdigit())
    # Return last 9 digits (e.g. 911223344 matches 0911223344 and 251911223344)
    return digits[-9:] if len(digits) >= 9 else digits


def _strip_ethio_prefix(phone: str) -> str:
    """Strips formatting and 251/0 trunk prefix while preserving '*' mask chars."""
    cleaned = "".join(ch for ch in phone if ch.isdigit() or ch == "*")
    if cleaned.startswith("251") and len(cleaned) >= 10:
        cleaned = cleaned[3:]
    elif cleaned.startswith("0") and len(cleaned) >= 10:
        cleaned = cleaned[1:]
    return cleaned


def match_masked_or_full_phone(sms_phone: Optional[str], bid_phone: Optional[str]) -> bool:
    """
    Matches bidder's full phone (e.g. '0911229999') against either a full SMS phone
    or a Telebirr-masked phone (e.g. '2519****9999').
    """
    if not sms_phone or not bid_phone:
        return False
    norm_bid = normalize_phone(bid_phone)
    if len(norm_bid) < 7:
        return False

    cleaned_sms = _strip_ethio_prefix(sms_phone)
    if "*" not in cleaned_sms:
        norm_sms = normalize_phone(sms_phone)
        return bool(norm_sms) and norm_sms == norm_bid

    first_star = cleaned_sms.index("*")
    last_star = cleaned_sms.rindex("*")
    prefix = cleaned_sms[:first_star]
    suffix = cleaned_sms[last_star + 1:]

    if len(suffix) < 3:
        return False
    if prefix and not norm_bid.startswith(prefix):
        return False
    return norm_bid.endswith(suffix)


def names_match_loosely(name_a: Optional[str], name_b: Optional[str]) -> bool:
    """Checks if two Telebirr account names share at least one meaningful name token."""
    if not name_a or not name_b:
        return False
    tokens_a = {t.lower() for t in name_a.split() if len(t) >= 2}
    tokens_b = {t.lower() for t in name_b.split() if len(t) >= 2}
    return bool(tokens_a & tokens_b)


from app.payments import promote_purgatory_to_heaven, reconcile_sms_with_purgatory  # noqa: E402,F401
