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
    envelope = encrypt_envelope(payload, CHANNEL_STATE["encryption_key"])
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


async def promote_purgatory_to_heaven(
    db: AsyncSession,
    purgatory_row: dict,
    sms_transaction_id: str,
    sms_amount: Decimal,
    approval_mode: str = "auto_approval",
    actor: str = "system",
) -> dict:
    """
    Transfers a bid from Purgatory into the permanent Heaven table (bids).
    Atomically issues a verified ticket and registers the bid.
    """
    user_id = purgatory_row["user_id"]
    item_id = purgatory_row["item_id"]
    bid_amount = Decimal(str(purgatory_row["bid_amount"]))
    purgatory_id = purgatory_row["purgatory_id"]

    # 1. Issue verified ticket
    gen_ticket_id = str(uuid.uuid4())
    ticket_res = await db.execute(
        text("""
            INSERT INTO tickets (
                ticket_id, provider, transaction_id, item_id, user_id, amount_etb, status, used_at
            )
            VALUES (
                :tid, 'telebirr', :tx_id, :item_id, :user_id, :amount, 'used', CURRENT_TIMESTAMP
            )
            ON CONFLICT (transaction_id) DO UPDATE SET status = 'used'
            RETURNING ticket_id
        """),
        {
            "tid": gen_ticket_id,
            "tx_id": sms_transaction_id.strip().upper(),
            "item_id": str(item_id),
            "user_id": user_id,
            "amount": float(sms_amount)
        }
    )
    ticket_id = ticket_res.scalar() or gen_ticket_id

    # 2. Insert into Heaven (bids table)
    gen_bid_id = str(uuid.uuid4())
    try:
        bid_res = await db.execute(
            text("""
                INSERT INTO bids (bid_id, item_id, user_id, bid_amount, ticket_id)
                VALUES (:bid_id, :item_id, :user_id, :bid_amount, :ticket_id)
                RETURNING bid_id
            """),
            {
                "bid_id": gen_bid_id,
                "item_id": str(item_id),
                "user_id": user_id,
                "bid_amount": float(bid_amount),
                "ticket_id": str(ticket_id)
            }
        )
        bid_id = bid_res.scalar() or gen_bid_id
    except Exception as e:
        if "idx_unique_user_item_bid" in str(e):
            # Same user bid duplicate amount.
            logger.warning(f"User {user_id} bid duplicate amount {bid_amount} for item {item_id}.")
            bid_id = None
        else:
            raise

    # 3. Update Purgatory status to 'matched'
    await db.execute(
        text("""
            UPDATE bids_purgatory
            SET status = 'matched'
            WHERE purgatory_id = :purgatory_id
        """),
        {"purgatory_id": purgatory_id}
    )

    # 4. Notify bidder via Telegram Bot with standard user-facing terms
    item_title = "Auction Item"
    item_info = await db.execute(
        text("SELECT title FROM items WHERE item_id = :item_id"),
        {"item_id": item_id}
    )
    item_title = item_info.scalar() or "Auction Item"

    if bot:
        try:
            await bot.send_message(
                chat_id=user_id,
                text=(
                    f"**Payment Confirmed**\n\n"
                    f"Telebirr Reference: `{sms_transaction_id}`\n"
                    f"Item: **{item_title}**\n"
                    f"Your bid of **{bid_amount:.2f} ETB** is now confirmed and active in the auction."
                ),
                parse_mode="Markdown"
            )
        except Exception as e:
            logger.warning(f"Could not send bot notification to user {user_id}: {e}")

    await log_activity(
        db,
        event_type=approval_mode,
        actor=actor,
        summary=f"Bid {bid_amount:.2f} ETB confirmed for '{item_title}' (Txn: {sms_transaction_id})",
        details={
            "purgatory_id": str(purgatory_id),
            "bid_id": str(bid_id) if bid_id else None,
            "user_id": user_id,
            "item_id": str(item_id),
            "transaction_id": sms_transaction_id,
            "amount_etb": float(sms_amount),
            "bid_amount": float(bid_amount),
        },
    )

    return {
        "status": "promoted_to_heaven",
        "purgatory_id": str(purgatory_id),
        "ticket_id": str(ticket_id),
        "bid_id": str(bid_id) if bid_id else None,
        "bid_amount": float(bid_amount)
    }


async def reconcile_sms_with_purgatory(
    db: AsyncSession,
    sms_transaction_id: str,
    sms_amount: Decimal,
    payer_phone: Optional[str],
    payer_name: Optional[str] = None
) -> Optional[dict]:
    """
    Runs comparison engine: attempts to match an incoming SMS against pending purgatory bids.
    Supports both exact Txn ID matching and masked Telebirr phone matching (e.g. 2519****9999).
    """
    clean_tx = sms_transaction_id.strip().upper()
    is_pg = bool(db.bind and db.bind.dialect.name == "postgresql")
    lock_clause = "FOR UPDATE SKIP LOCKED" if is_pg else ""

    # 1. Match by claimed transaction ID
    match_res = await db.execute(
        text(f"""
            SELECT p.purgatory_id, p.item_id, p.user_id, p.telebirr_phone, p.telebirr_name,
                   p.bid_amount, p.claimed_amount
            FROM bids_purgatory p
            JOIN items i ON p.item_id = i.item_id
            WHERE p.status IN ('pending_match', 'complaint_submitted')
              AND i.status = 'active'
              AND UPPER(p.claimed_tx_id) = :clean_tx
              AND p.claimed_amount = :sms_amount
            ORDER BY p.created_at ASC
            LIMIT 1
            {lock_clause}
        """),
        {"clean_tx": clean_tx, "sms_amount": float(sms_amount)}
    )
    purgatory_row = match_res.mappings().first()

    # 2. Secondary match by phone number (supporting masked 2519****9999) + ticket price
    if not purgatory_row and payer_phone:
        cand_res = await db.execute(
            text("""
                SELECT p.purgatory_id, p.item_id, p.user_id, p.telebirr_phone, p.telebirr_name,
                       p.bid_amount, p.claimed_amount
                FROM bids_purgatory p
                JOIN items i ON p.item_id = i.item_id
                WHERE p.status IN ('pending_match', 'complaint_submitted')
                  AND i.status = 'active'
                  AND p.claimed_amount = :sms_amount
                ORDER BY p.created_at ASC
                LIMIT 50
            """),
            {"sms_amount": float(sms_amount)}
        )
        candidates = [
            row for row in cand_res.mappings().all()
            if match_masked_or_full_phone(payer_phone, row["telebirr_phone"])
        ]
        if candidates:
            name_matched = [c for c in candidates if names_match_loosely(payer_name, c["telebirr_name"])]
            chosen = name_matched[0] if name_matched else candidates[0]
            if is_pg:
                locked = await db.execute(
                    text("""
                        SELECT p.purgatory_id, p.item_id, p.user_id, p.telebirr_phone, p.telebirr_name,
                               p.bid_amount, p.claimed_amount
                        FROM bids_purgatory p
                        WHERE p.purgatory_id = :p_id
                          AND p.status IN ('pending_match', 'complaint_submitted')
                        FOR UPDATE SKIP LOCKED
                    """),
                    {"p_id": chosen["purgatory_id"]}
                )
                purgatory_row = locked.mappings().first()
            else:
                purgatory_row = chosen

    if purgatory_row:
        logger.info(f"MATCH FOUND: SMS {clean_tx} matches Purgatory {purgatory_row['purgatory_id']}")
        promotion = await promote_purgatory_to_heaven(
            db,
            purgatory_row,
            clean_tx,
            sms_amount,
            approval_mode="auto_approval",
            actor="sms_reconciler",
        )
        # Update sms record
        await db.execute(
            text("""
                UPDATE telebirr_sms_payments
                SET matched_status = 'matched_purgatory',
                    matched_purgatory_id = :purgatory_id
                WHERE transaction_id = :clean_tx
            """),
            {"clean_tx": clean_tx, "purgatory_id": purgatory_row["purgatory_id"]}
        )
        return promotion

    return None
