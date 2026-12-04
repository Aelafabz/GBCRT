import base64
import hashlib
import json
import socket
import logging
from decimal import Decimal
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import (
    TELEBIRR_ENCRYPTION_KEY,
    get_public_base_url,
    set_runtime_public_urls,
)
from app.bot import bot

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
    return {
        "active_channel": active_key,
        "active_url": active_url,
        "encryption_enabled": CHANNEL_STATE["encryption_enabled"],
        "encryption_key": CHANNEL_STATE["encryption_key"],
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
    sms_amount: Decimal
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
    ticket_res = await db.execute(
        text("""
            INSERT INTO tickets (
                provider, transaction_id, item_id, user_id, amount_etb, status, used_at
            )
            VALUES (
                'telebirr', :tx_id, :item_id, :user_id, :amount, 'used', CURRENT_TIMESTAMP
            )
            ON CONFLICT (transaction_id) DO UPDATE SET status = 'used'
            RETURNING ticket_id
        """),
        {
            "tx_id": sms_transaction_id.strip().upper(),
            "item_id": item_id,
            "user_id": user_id,
            "amount": float(sms_amount)
        }
    )
    ticket_id = ticket_res.scalar()

    # 2. Insert into Heaven (bids table)
    try:
        bid_res = await db.execute(
            text("""
                INSERT INTO bids (item_id, user_id, bid_amount, ticket_id)
                VALUES (:item_id, :user_id, :bid_amount, :ticket_id)
                RETURNING bid_id
            """),
            {
                "item_id": item_id,
                "user_id": user_id,
                "bid_amount": float(bid_amount),
                "ticket_id": ticket_id
            }
        )
        bid_id = bid_res.scalar()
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

    # 4. Notify bidder via Telegram Bot if available
    if bot:
        try:
            item_info = await db.execute(
                text("SELECT title FROM items WHERE item_id = :item_id"),
                {"item_id": item_id}
            )
            item_title = item_info.scalar() or "Auction Item"
            await bot.send_message(
                chat_id=user_id,
                text=(
                    f"**PAYMENT CONFIRMED (HEAVEN REACHED)**\n\n"
                    f"Telebirr Txn: `{sms_transaction_id}`\n"
                    f"Item: **{item_title}**\n"
                    f"Your bid of **{bid_amount:.2f} ETB** is now confirmed in the auction!\n\n"
                    f"Status: Active in Heaven"
                ),
                parse_mode="Markdown"
            )
        except Exception as e:
            logger.warning(f"Could not send bot notification to user {user_id}: {e}")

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
        promotion = await promote_purgatory_to_heaven(db, purgatory_row, clean_tx, sms_amount)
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
