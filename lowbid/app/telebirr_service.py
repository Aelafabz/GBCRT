import base64
import hashlib
import json
import os
import socket
import logging

from app.config import (
    TELEBIRR_ENCRYPTION_KEY,
    get_public_base_url,
)

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

logger = logging.getLogger("telebirr_service")

# In-memory channel status
CHANNEL_STATE = {
    "active_channel": "local_network",  # 'local_network', 'emulator', 'production'
    "custom_production_url": "",
    "encryption_enabled": True,
    "encryption_key": TELEBIRR_ENCRYPTION_KEY,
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
):
    if channel in ("local_network", "emulator", "production"):
        CHANNEL_STATE["active_channel"] = channel
    if production_url is not None:
        CHANNEL_STATE["custom_production_url"] = production_url.strip()
    if encryption_key is not None:
        CHANNEL_STATE["encryption_key"] = encryption_key.strip()
    if encryption_enabled is not None:
        CHANNEL_STATE["encryption_enabled"] = encryption_enabled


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
