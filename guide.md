 How the Components Run Together
  
  In this project, launching the FastAPI backend (Projects/Gibi chereta/lowbid/main.py) automatically starts all three backend services inside a single process:                                               
                                                                                                                                                                                                               
  1. FastAPI Web & API Server (Webhooks, Bidder WebApp /webapp/index.html, Monitoring GUI /dashboard)                                                                                                          
  2. APScheduler Worker (Projects/Gibi chereta/lowbid/app/worker.py) — closes expired auctions every 5 seconds, moves unconfirmed Purgatory bids to Hell, and purges expired Hell records after 30 days        
  3. Telegram Bot Polling (Projects/Gibi chereta/lowbid/app/bot.py) — automatically starts if BOT_TOKEN is present in .env                                                                                     
                                                                                                                                                                                                               
  │ Important                                                                                                                                                                                
  │ Do not run the legacy Projects/Gibi chereta/lowbid/bot.py alongside uvicorn main:app, and do not run multiple Uvicorn --workers > 1. Running two bot pollers causes Telegram Conflict: terminated by other 
  │ getUpdates request errors, and CHANNEL_STATE / apscheduler run in-process.
  ──────
  Part 1: Testing Environment (Local Machine + Same Wi-Fi)
  
  1. Start Databases (PostgreSQL & Redis)
  
  Ensure PostgreSQL (lub_auction) and Redis are running locally:
  
    sudo systemctl start postgresql redis
    # Or verify connectivity:
    redis-cli ping   # Should return PONG
  
  2. Configure .env for Testing
  
  Edit Projects/Gibi chereta/lowbid/.env inside /home/aelaf/Projects/Gibi chereta/lowbid:                                                                                                                      
  
    BOT_TOKEN=<YOUR_TELEGRAM_BOT_TOKEN>
    BOT_USERNAME=<YOUR_BOT_USERNAME>
    CHANNEL_ID=<YOUR_CHANNEL_ID>
    ADMIN_IDS=<YOUR_TELEGRAM_NUMERIC_USER_ID>
                                                                                                                                                                                                               
    PUBLIC_BASE_URL=http://localhost:8000                                                                                                                                                                      
    WEBAPP_URL=https://<YOUR_CLOUDFLARED_URL>/webapp/index.html   # Needed for Telegram Mini App button                                                                                                        
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/lub_auction
    REDIS_URL=redis://localhost:6379/0
  
    TELEBIRR_ENCRYPTION_KEY=telebirr-secret-encryption-key-2026!
    MERCHANT_ACCOUNT_HOLDER=LUB Auctions Ethiopia
    MERCHANT_TELEBIRR_PHONE=0911223344
  
  (Note: Telegram Mini Apps require an HTTPS URL for WEBAPP_URL. Use cloudflared from Part 2 if testing inside the Telegram app itself.)
  
  3. Launch Backend + Bot
  
    cd "/home/aelaf/Projects/Gibi chereta/lowbid"
    source venv/bin/activate
    uvicorn main:app --host 0.0.0.0 --port 8000 --reload
  
  • Wait for Application startup complete. in the terminal.
  • Open the Monitoring Dashboard in your browser: http://localhost:8000/dashboard.                                                                                                                            
  • Copy the Local Network URL displayed on the dashboard (e.g. http://192.168.1.3:8000/api/telebirr/webhook).                                                                                                 
  
  4. Launch & Connect the Android App
  
  1. Install the APK on your phone (on the same Wi-Fi network as your PC):
    adb install -r "/home/aelaf/Projects/Gibi chereta/telebirr-forwarder/app/build/outputs/apk/debug/app-debug.apk"
  
  2. Open Telebirr Forwarder on your phone and allow SMS and Notification permissions.
  3. Open Settings (gear icon) and set:
      • Target Webhook URL: http://<YOUR_LAN_IP>:8000/api/telebirr/webhook
      • Enable AES-256-GCM Encryption: ON
      • Encryption Key: telebirr-secret-encryption-key-2026!
      • Included Senders: telebirr, 127
      • Parsing Engine: Telebirr Standard
  4. Tap Request Battery Exemption so Android does not sleep the forwarder.
  5. Tap Save, then Send Test Webhook.
      • App should show Success! Server responded with HTTP 200.
      • Dashboard badge should switch to ● Phone Forwarder Online.
  
  
  5. Run a Full Test Flow
  
  1. Publish an auction via Bot: Message your bot in Telegram:
    /publish Test iPhone | 1 | 50
  (Admin ID must match ADMIN_IDS in .env.)
  2. Place a bid: Open the Mini App link from your channel (or http://localhost:8000/webapp/index.html?item_id=<ITEM_UUID>), enter your Telebirr phone (e.g. 0911229999), name, and bid amount, then submit.   
  The bid appears in Purgatory on /dashboard.                                                                                                                                                                  
  3. Send/Simulate Telebirr SMS: Either make a real transfer or tap the Simulate (+) button in the Android app using the real Telebirr preset (2519****9999).                                                  
  4. Verify: The phone encrypts and forwards the SMS → server decrypts, matches 2519****9999 + amount → promotes the bid to Heaven.                                                                            
  ──────                                                                                                                                                                                                       
  Part 2: Production Option 1 — Locally Hosted Backend with cloudflared                                                                                                                                        
                                                                                                                                                                                                               
  Use this when running the server on your local computer/server behind a router without opening ports or buying a VPS, while exposing HTTPS publicly for both the Telegram Mini App and Phone Forwarder over  
  mobile data.                                                                                                                                                                                                 
                                                                                                                                                                                                               
  1. Install cloudflared                                                                                                                                                                                       
                                                                                                                                                                                                               
    # Arch Linux:                                                                                                                                                                                              
    sudo pacman -S cloudflared                                                                                                                                                                                 
                                                                                                                                                                                                               
    # Ubuntu / Debian:                                                                                                                                                                                         
    curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cloudflared.deb                                                                                  
    sudo dpkg -i cloudflared.deb                                                                                                                                                                               
                                                                                                                                                                                                               
  2A. Quick Tunnel (Fast Setup, Temporary URL)                                                                                                                                                                 
                                                                                                                                                                                                               
  Best for live testing over 4G/5G without a custom domain (URL changes each restart):                                                                                                                         
                                                                                                                                                                                                               
    cloudflared tunnel --url http://localhost:8000                                                                                                                                                             
                                                                                                                                                                                                               
  Copy the generated https://something-random.trycloudflare.com URL.                                                                                                                                           
                                                                                                                                                                                                               
  2B. Persistent Production Tunnel (Fixed Domain — Recommended)                                                                                                                                                
                                                                                                                                                                                                               
  If you own a domain managed by Cloudflare DNS (e.g., auction.yourdomain.com):                                                                                                                                
                                                                                                                                                                                                               
  1. Authenticate:                                                                                                                                                                                             
    cloudflared tunnel login                                                                                                                                                                                   
                                                                                                                                                                                                               
  2. Create a named tunnel:                                                                                                                                                                                    
    cloudflared tunnel create lowbid-prod                                                                                                                                                                      
                                                                                                                                                                                                               
  3. Route DNS to your tunnel:                                                                                                                                                                                 
    cloudflared tunnel route dns lowbid-prod auction.yourdomain.com                                                                                                                                            
                                                                                                                                                                                                               
  4. Create ~/.cloudflared/config.yml:                                                                                                                                                                         
    tunnel: <TUNNEL_UUID_FROM_CREATE_STEP>                                                                                                                                                                     
    credentials-file: /home/<USER>/.cloudflared/<TUNNEL_UUID>.json                                                                                                                                             
                                                                                                                                                                                                               
    ingress:                                                                                                                                                                                                   
      - hostname: auction.yourdomain.com                                                                                                                                                                       
        service: http://127.0.0.1:8000                                                                                                                                                                         
      - service: http_status:404                                                                                                                                                                               
                                                                                                                                                                                                               
  5. Run as a background service:                                                                                                                                                                              
    sudo cloudflared service install                                                                                                                                                                           
    sudo systemctl enable --now cloudflared                                                                                                                                                                    
                                                                                                                                                                                                               
                                                                                                                                                                                                               
  3. Update Backend & Phone for cloudflared                                                                                                                                                                    
                                                                                                                                                                                                               
  1. Update Projects/Gibi chereta/lowbid/.env:                                                                                                                                                                 
    PUBLIC_BASE_URL=https://auction.yourdomain.com                                                                                                                                                             
    WEBAPP_URL=https://auction.yourdomain.com/webapp/index.html                                                                                                                                                
    TELEBIRR_ENCRYPTION_KEY=<GENERATE_STRONG_32+_CHAR_SECRET>                                                                                                                                                  
                                                                                                                                                                                                               
  2. Start backend (no --reload in production):                                                                                                                                                                
    cd "/home/aelaf/Projects/Gibi chereta/lowbid"                                                                                                                                                              
    source venv/bin/activate                                                                                                                                                                                   
    uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1                                                                                                                                                  
                                                                                                                                                                                                               
  3. On /dashboard (https://auction.yourdomain.com/dashboard), switch Active Channel to Production Public URL (optional for display) and configure the Android App Settings:                                   
      • Target Webhook URL: https://auction.yourdomain.com/api/telebirr/webhook                                                                                                                                
      • Encryption Key: Must match TELEBIRR_ENCRYPTION_KEY in .env                                                                                                                                             
      • AES Encryption: ON                                                                                                                                                                                     
                                                                                                                                                                                                               
  ──────                                                                                                                                                                                                       
  Part 3: Production Option 2 — Hosting Provider / Cloud VPS (Docker + HTTPS)                                                                                                                                  
                                                                                                                                                                                                               
  Use this for 24/7 production deployment on a VPS (DigitalOcean, Hetzner, AWS EC2, Contabo, etc.) with Ubuntu 22.04/24.04.                                                                                    
                                                                                                                                                                                                               
  1. Prepare the VPS                                                                                                                                                                                           
                                                                                                                                                                                                               
  SSH into your server and install Docker & Docker Compose:                                                                                                                                                    
                                                                                                                                                                                                               
    sudo apt update && sudo apt install -y docker.io docker-compose-plugin caddy git                                                                                                                           
    sudo systemctl enable --now docker                                                                                                                                                                         
                                                                                                                                                                                                               
  Clone/upload the lowbid project to /opt/lowbid.                                                                                                                                                              
                                                                                                                                                                                                               
  2. Configure Production .env & Passwords                                                                                                                                                                     
                                                                                                                                                                                                               
  In /opt/lowbid/.env:                                                                                                                                                                                         
                                                                                                                                                                                                               
    BOT_TOKEN=<PRODUCTION_BOT_TOKEN>                                                                                                                                                                           
    BOT_USERNAME=<PRODUCTION_BOT_USERNAME>                                                                                                                                                                     
    CHANNEL_ID=<PRODUCTION_CHANNEL_ID>                                                                                                                                                                         
    ADMIN_IDS=<YOUR_ADMIN_TELEGRAM_ID>                                                                                                                                                                         
                                                                                                                                                                                                               
    PUBLIC_BASE_URL=https://api.yourdomain.com                                                                                                                                                                 
    WEBAPP_URL=https://api.yourdomain.com/webapp/index.html                                                                                                                                                    
                                                                                                                                                                                                               
    DATABASE_URL=postgresql+asyncpg://postgres:<STRONG_DB_PASSWORD>@db:5432/lub_auction                                                                                                                        
    REDIS_URL=redis://redis:6379/0                                                                                                                                                                             
                                                                                                                                                                                                               
    TELEBIRR_ENCRYPTION_KEY=<STRONG_RANDOM_SECRET_KEY>                                                                                                                                                         
    MERCHANT_ACCOUNT_HOLDER=Your Business Name                                                                                                                                                                 
    MERCHANT_TELEBIRR_PHONE=09XXXXXXXX                                                                                                                                                                         
                                                                                                                                                                                                               
  (Update POSTGRES_PASSWORD and DATABASE_URL in Projects/Gibi chereta/lowbid/docker-compose.yml to match <STRONG_DB_PASSWORD>, and restrict port 5432 and 6379 in docker-compose.yml or UFW firewall so        
  Postgres/Redis are not exposed publicly.)                                                                                                                                                                    
                                                                                                                                                                                                               
  3. Launch Stack with Docker Compose                                                                                                                                                                          
                                                                                                                                                                                                               
    cd /opt/lowbid                                                                                                                                                                                             
    docker compose up --build -d                                                                                                                                                                               
    docker compose logs -f app                                                                                                                                                                                 
                                                                                                                                                                                                               
  Confirm you see Application startup complete. and no errors.                                                                                                                                                 
                                                                                                                                                                                                               
  4. Configure HTTPS Reverse Proxy (Caddy)                                                                                                                                                                     
                                                                                                                                                                                                               
  Telegram Mini Apps and secure phone webhooks require HTTPS. Edit /etc/caddy/Caddyfile:                                                                                                                       
                                                                                                                                                                                                               
    api.yourdomain.com {
        reverse_proxy 127.0.0.1:8000
    }
  
  Reload Caddy (automatically provisions Let's Encrypt TLS certificates):
  
    sudo systemctl reload caddy
    sudo ufw allow 80,443/tcp
    sudo ufw allow OpenSSH
    sudo ufw enable
  
  │ Warning
  │ Secure /dashboard and /api/telebirr/admin/* before going live on a public domain (for example, restrict access by IP or add Basic Auth inside your Caddyfile / reverse proxy) so unauthorized visitors     
  │ cannot view Purgatory/Hell records or trigger manual-match / simulate-sms.
  
  Example Caddy basic auth on /dashboard and admin/monitor routes:
  
    api.yourdomain.com {
        @protected path /dashboard* /api/telebirr/admin/* /api/telebirr/dashboard/* /api/telebirr/channel/*
        basic_auth @protected {
            admin <CADDY_HASHED_PASSWORD>   # Generate with: caddy hash-password
        }
        reverse_proxy 127.0.0.1:8000
    }
  
  5. Production Phone Gateway Setup
  
  1. Build a signed release APK from Projects/Gibi chereta/telebirr-forwarder:
    ./gradlew assembleRelease
  
  2. Install on a dedicated Android phone holding the merchant SIM card.
  3. Configure the app:
      • Target Webhook URL: https://api.yourdomain.com/api/telebirr/webhook
      • AES Encryption: ON, matching TELEBIRR_ENCRYPTION_KEY
      • Battery Optimization: Disabled ("Unrestricted" battery usage for Telebirr Forwarder)
      • Connectivity: Keep both Wi-Fi and Mobile Data enabled so WorkManager immediately flushes queued SMS if Wi-Fi drops.
      • Boot Persistence: Already handled by Projects/Gibi chereta/telebirr-forwarder/app/src/main/java/com/telebirr/forwarder/receiver/BootReceiver.kt — if the phone reboots, pending queued SMS resume      
      automatically.
  
  ──────
  Quick Verification Checklist
  
   Check                                                                                                │ Expected Result
  ──────────────────────────────────────────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────
   curl https://<HOST>/health                                                                           │ {"status":"healthy"}
   https://<HOST>/dashboard                                                                             │ Loads real-time Purgatory / Heaven / Hell GUI
   Bot /publish Item | 24 | 50                                                                          │ Posts auction card to Telegram channel with Mini App button
   App Test Connection button                                                                           │ Returns HTTP 200 and sets Dashboard badge to Phone Forwarder Online
   Encryption Key Check                                                                                 │ TELEBIRR_ENCRYPTION_KEY in .env matches Encryption Key in App Settings

