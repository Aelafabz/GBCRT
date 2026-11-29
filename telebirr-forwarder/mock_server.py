#!/usr/bin/env python3
"""
Telebirr Forwarder - Mock HTTP Webhook Test Server with AES-256-GCM Decryption
Decrypts encrypted forwarder payloads on-the-fly and prints transaction breakdowns.

Usage:
    python mock_server.py
    python mock_server.py --port 8080
    python mock_server.py --key "my-custom-key"
    python mock_server.py --status 500   # To simulate server error & test app queue retention
"""

import sys
import json
import base64
import hashlib
import argparse
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

# ANSI Colors
GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
RED = "\033[91m"
MAGENTA = "\033[95m"
BOLD = "\033[1m"
RESET = "\033[0m"

RESPONSE_CODE = 200
ENCRYPTION_KEY_RAW = "telebirr-secret-encryption-key-2026!"
DERIVED_KEY = None

def derive_key(key_str: str) -> bytes:
    key_str = key_str.strip()
    try:
        decoded = base64.b64decode(key_str)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    return hashlib.sha256(key_str.encode("utf-8")).digest()

def decrypt_payload(envelope: dict, key: bytes) -> dict:
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("cryptography library not installed. Cannot decrypt AES-256-GCM.")

    iv = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["ciphertext"])

    aesgcm = AESGCM(key)
    decrypted_bytes = aesgcm.decrypt(iv, ciphertext, None)
    return json.loads(decrypted_bytes.decode("utf-8"))

class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(content_length).decode("utf-8")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        print(f"\n{BOLD}{CYAN}═══════════════════════════════════════════════════════════════{RESET}")
        print(f"{BOLD}[{now_str}] Incoming Webhook Delivery{RESET}")
        print(f"Path: {self.path} | Client: {self.client_address[0]}")

        # Auth & Custom Headers
        auth_header = self.headers.get("Authorization")
        api_key = self.headers.get("X-API-KEY")
        if auth_header:
            print(f"Auth Header: {YELLOW}{auth_header}{RESET}")
        if api_key:
            print(f"API Key:     {YELLOW}{api_key}{RESET}")

        try:
            payload = json.loads(raw_body)
            event = payload.get("event", "unknown")
            queue_id = payload.get("queue_id", "N/A")
            is_encrypted = payload.get("is_encrypted", False)

            if event == "ping_test":
                print(f"{GREEN}✓ Ping Connection Test Received successfully!{RESET}")
            elif is_encrypted:
                print(f"Security:     {MAGENTA}{BOLD}🔒 AES-256-GCM ENCRYPTED PAYLOAD{RESET}")
                envelope = payload.get("encrypted_envelope", {})
                try:
                    decrypted = decrypt_payload(envelope, DERIVED_KEY)
                    print(f"Decryption:   {GREEN}✓ Decrypted and Authenticated successfully!{RESET}")
                    self.display_transaction(decrypted)
                except Exception as e:
                    print(f"Decryption:   {RED}✗ FAILED to decrypt payload: {e}{RESET}")
                    print(f"{YELLOW}Check that your server key matches the app settings key!{RESET}")
            else:
                print(f"Security:     {YELLOW}Plaintext (Encryption Disabled){RESET}")
                self.display_transaction(payload)

        except Exception as e:
            print(f"{YELLOW}Raw Body:{RESET}\n{raw_body}")

        # Send response
        status = RESPONSE_CODE
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()

        if status == 200:
            resp = json.dumps({"status": "success", "message": "Transaction acknowledged and processed"}).encode("utf-8")
            print(f"Response:     {GREEN}200 OK (Acknowledged){RESET}")
        else:
            resp = json.dumps({"status": "error", "message": f"Simulated server error {status}"}).encode("utf-8")
            print(f"Response:     {RED}{status} Error (Will trigger client backoff queue retention){RESET}")

        self.wfile.write(resp)

    def display_transaction(self, data: dict):
        queue_id = data.get("queue_id", "N/A")
        retry_count = data.get("retry_count", 0)
        parsed = data.get("parsed_transaction", {})
        amount = parsed.get("amount")
        txn_id = parsed.get("transaction_id")
        txn_type = parsed.get("transaction_type")
        counterparty = parsed.get("payer_or_sender") or parsed.get("recipient")
        raw_sms = data.get("raw_body")

        print(f"Queue ID:     {CYAN}{queue_id}{RESET} (Retry Count: {retry_count})")
        print(f"Type:         {BOLD}{txn_type}{RESET}")
        if amount is not None:
            print(f"Amount:       {GREEN}{BOLD}ETB {amount:,.2f}{RESET}")
        if txn_id:
            print(f"Txn ID:       {BOLD}{txn_id}{RESET}")
        if counterparty:
            print(f"Counterparty: {counterparty}")
        if raw_sms:
            print(f"Raw SMS:      \"{raw_sms}\"")

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        resp = json.dumps({
            "service": "Telebirr Mock Forwarding Server",
            "crypto": "AES-256-GCM Supported" if CRYPTO_AVAILABLE else "cryptography lib missing",
            "status": "ready"
        }).encode("utf-8")
        self.wfile.write(resp)

    def log_message(self, format, *args):
        return

def main():
    global RESPONSE_CODE, ENCRYPTION_KEY_RAW, DERIVED_KEY

    parser = argparse.ArgumentParser(description="Telebirr Webhook Test Server with AES-256-GCM")
    parser.add_argument("--port", type=int, default=8080, help="Port to listen on (default: 8080)")
    parser.add_argument("--status", type=int, default=200, help="HTTP response code to return (default: 200)")
    parser.add_argument("--key", type=str, default="telebirr-secret-encryption-key-2026!", help="AES-256 secret key matching app")
    args = parser.parse_args()

    RESPONSE_CODE = args.status
    ENCRYPTION_KEY_RAW = args.key
    DERIVED_KEY = derive_key(ENCRYPTION_KEY_RAW)

    server = HTTPServer(("0.0.0.0", args.port), WebhookHandler)
    print(f"{BOLD}{GREEN}================================================================{RESET}")
    print(f"{BOLD}{GREEN}  Telebirr Mock Server (AES-256-GCM Decryption Enabled)         {RESET}")
    print(f"{BOLD}{GREEN}================================================================{RESET}")
    print(f"Listening on:    {BOLD}http://0.0.0.0:{args.port}/api/telebirr-webhook{RESET}")
    print(f"Decryption Key:  {MAGENTA}{ENCRYPTION_KEY_RAW}{RESET}")
    print(f"Configured Code: {BOLD}{RESPONSE_CODE}{RESET}")
    print("Press Ctrl+C to stop server.\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n{YELLOW}Server stopped.{RESET}")

if __name__ == "__main__":
    main()
