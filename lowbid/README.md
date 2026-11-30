# Lowest Unique Bid Auction Bot System

## Setup

1. Copy `.env.example` to `.env` and configure `BOT_TOKEN`, `BOT_USERNAME`, `CHANNEL_ID`, `MERCHANT_TELEBIRR_PHONE`, `TELEBIRR_ENCRYPTION_KEY`, and `POSTGRES_PASSWORD`.
2. Start PostgreSQL, Redis, and the application (from `lowbid/` or the repository root):
   ```bash
   docker compose up --build -d
   ```
   To also run the Telebirr webhook mock server from the repository root:
   ```bash
   docker compose --profile mock up --build -d
   ```
3. Expose port `8000` over HTTPS for the Telegram Mini App:
   ```bash
   cloudflared tunnel --url http://localhost:8000
   ```
