# Lowest Unique Bid Auction Bot System

## Setup

1. Copy `.env.example` to `.env` and configure `BOT_TOKEN`, `BOT_USERNAME`, `CHANNEL_ID`, `MERCHANT_TELEBIRR_PHONE`, `TELEBIRR_ENCRYPTION_KEY`, `URL_SYNC_KEY` (distinct 24+ char random secrets), `POSTGRES_PASSWORD`, and `CLOUDFLARE_TUNNEL_TOKEN` (for `gibichereta.com.et` and its subdomains; leave empty to fall back to a temporary `trycloudflare.com` tunnel).
2. Start PostgreSQL, Redis, the application, and the Cloudflare tunnel from the repository root (or run `sh launch.sh` to auto-generate missing secrets):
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
