# Lowest Unique Bid Auction Bot System

## Setup

1. Copy `.env.example` to `.env` and configure `BOT_TOKEN`, `BOT_USERNAME`, `CHANNEL_ID`, `MERCHANT_TELEBIRR_PHONE`, `TELEBIRR_ENCRYPTION_KEY` (24+ char random secret), and `POSTGRES_PASSWORD`.
2. Run `sh setup-tunnel.sh` once to authorize and create the `gbcrt` Cloudflare Tunnel for `gibichereta.com.et` and its subdomains (`api.`, `admin.`).
3. Start PostgreSQL, Redis, the application, and `cloudflared` from the repository root (or run `sh launch.sh` to auto-generate missing secrets):
   ```bash
   docker compose up --build -d
   ```
   To stop all services:
   ```bash
   sh stop.sh
   ```
   To also run the Telebirr webhook mock server from the repository root:
   ```bash
   docker compose --profile mock up --build -d
   ```
