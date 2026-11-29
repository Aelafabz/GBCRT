import hmac
import hashlib
import json
import time
from urllib.parse import urlencode

def generate_mock_init_data(bot_token: str, user_id: int, username: str) -> str:
    """Generates a valid HMAC-SHA256 signed Telegram WebApp initData header for local testing."""
    user_json = json.dumps({"id": user_id, "username": username, "first_name": username}, separators=(",", ":"))
    auth_date = str(int(time.time()))
    data = {"auth_date": auth_date, "user": user_json}

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    data["hash"] = sig_hash
    return urlencode(data)

if __name__ == "__main__":
    sample_token = "123456789:ABCDEF_your_telegram_bot_token"
    print("Mock X-Telegram-Init-Data Header for User 1001:")
    print(generate_mock_init_data(sample_token, 1001, "alice_et"))
