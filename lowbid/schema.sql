CREATE EXTENSION IF NOT EXISTS "pgcrypto";

DO $$ BEGIN
    CREATE TYPE auction_status AS ENUM ('active', 'closed', 'cancelled');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE ticket_status AS ENUM ('unused', 'used');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT PRIMARY KEY,
    username VARCHAR(255),
    telebirr_phone VARCHAR(50),
    telebirr_name VARCHAR(255),
    is_banned BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS items (
    item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,
    description TEXT,
    image_url TEXT,
    channel_post_id BIGINT,
    status auction_status DEFAULT 'active',
    deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    ticket_price_etb NUMERIC(10, 2) NOT NULL DEFAULT 50.00,
    winner_user_id BIGINT REFERENCES users(user_id),
    winning_bid NUMERIC(10, 2),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider VARCHAR(50) NOT NULL DEFAULT 'telebirr',
    transaction_id VARCHAR(150) UNIQUE NOT NULL,
    item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    amount_etb NUMERIC(10, 2) NOT NULL,
    status ticket_status DEFAULT 'unused',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    paid_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    used_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_tickets_user_item_status
    ON tickets (user_id, item_id, status);

-- HEAVEN TABLE: Permanent verified bids participating in lowest unique bid calculation
CREATE TABLE IF NOT EXISTS bids (
    bid_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    bid_amount NUMERIC(10, 2) NOT NULL CHECK (bid_amount > 0),
    ticket_id UUID UNIQUE REFERENCES tickets(ticket_id),
    bid_time TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_bids_item_amount
    ON bids (item_id, bid_amount);

CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_user_item_bid
    ON bids (item_id, user_id, bid_amount);

-- =========================================================================
-- TELEBIRR SMS PAYMENTS LOG & THE REALMS (PURGATORY, HEAVEN, HELL)
-- =========================================================================

-- Inbound SMS payments delivered from the Android Telebirr Forwarder APK
CREATE TABLE IF NOT EXISTS telebirr_sms_payments (
    sms_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    queue_id VARCHAR(100),
    transaction_id VARCHAR(100) UNIQUE NOT NULL,
    amount NUMERIC(10, 2) NOT NULL,
    payer_phone VARCHAR(50),
    payer_name VARCHAR(255),
    recipient VARCHAR(255),
    balance NUMERIC(10, 2),
    transaction_type VARCHAR(50) DEFAULT 'RECEIVED',
    raw_body TEXT NOT NULL,
    matched_status VARCHAR(50) DEFAULT 'unmatched', -- 'unmatched', 'matched_purgatory', 'manual_approved'
    matched_purgatory_id UUID,
    received_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_sms_tx_id ON telebirr_sms_payments (transaction_id);
CREATE INDEX IF NOT EXISTS idx_sms_payer_phone ON telebirr_sms_payments (payer_phone);

-- PURGATORY: Bids waiting for SMS confirmation from the phone forwarder
CREATE TABLE IF NOT EXISTS bids_purgatory (
    purgatory_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    telebirr_phone VARCHAR(50) NOT NULL,
    telebirr_name VARCHAR(255),
    claimed_tx_id VARCHAR(150),
    claimed_amount NUMERIC(10, 2) NOT NULL,
    bid_amount NUMERIC(10, 2) NOT NULL CHECK (bid_amount > 0),
    status VARCHAR(50) DEFAULT 'pending_match', -- 'pending_match', 'complaint_submitted', 'matched', 'moved_to_hell'
    complaint_at TIMESTAMP WITH TIME ZONE,
    complaint_notes TEXT,
    manual_eval_status VARCHAR(50) DEFAULT 'pending', -- 'pending', 'under_review', 'approved', 'rejected'
    idempotency_key VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_purgatory_status ON bids_purgatory (status);
CREATE INDEX IF NOT EXISTS idx_purgatory_tx_id ON bids_purgatory (claimed_tx_id);
CREATE INDEX IF NOT EXISTS idx_purgatory_phone ON bids_purgatory (telebirr_phone);
CREATE INDEX IF NOT EXISTS idx_purgatory_idempotency ON bids_purgatory (user_id, idempotency_key);
CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_purgatory_open_tx
    ON bids_purgatory (UPPER(claimed_tx_id))
    WHERE claimed_tx_id IS NOT NULL AND status IN ('pending_match', 'complaint_submitted');

-- HELL: Unconfirmed bids after auction close. Held 30 days for customer complaints, then terminated
CREATE TABLE IF NOT EXISTS bids_hell (
    hell_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    purgatory_id UUID NOT NULL,
    item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    telebirr_phone VARCHAR(50) NOT NULL,
    telebirr_name VARCHAR(255),
    claimed_tx_id VARCHAR(150),
    claimed_amount NUMERIC(10, 2) NOT NULL,
    bid_amount NUMERIC(10, 2) NOT NULL,
    reason VARCHAR(255) DEFAULT 'auction_closed_unconfirmed',
    moved_to_hell_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    complaint_deadline TIMESTAMP WITH TIME ZONE NOT NULL, -- moved_to_hell_at + 30 days
    complaint_submitted_at TIMESTAMP WITH TIME ZONE,
    complaint_notes TEXT,
    status VARCHAR(50) DEFAULT 'unclaimed' -- 'unclaimed', 'complaint_submitted', 'resolved_refunded', 'resolved_approved', 'terminated'
);

CREATE INDEX IF NOT EXISTS idx_hell_status ON bids_hell (status);
CREATE INDEX IF NOT EXISTS idx_hell_deadline ON bids_hell (complaint_deadline, status);

-- Unified Customer Complaints (displayed on Mobile App Complaints Tab & Dashboard)
CREATE TABLE IF NOT EXISTS complaints (
    complaint_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    purgatory_id UUID,
    hell_id UUID,
    item_id UUID,
    telebirr_phone VARCHAR(50) NOT NULL,
    telebirr_name VARCHAR(255),
    claimed_tx_id VARCHAR(150),
    claimed_amount NUMERIC(10, 2),
    bid_amount NUMERIC(10, 2),
    notes TEXT NOT NULL,
    status VARCHAR(50) DEFAULT 'open', -- 'open', 'resolved_approved', 'resolved_rejected'
    resolution_notes TEXT,
    resolved_by VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    resolved_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_complaints_status ON complaints (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_complaints_user ON complaints (user_id);

-- Activity & Audit Monitor
CREATE TABLE IF NOT EXISTS activity_logs (
    log_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type VARCHAR(80) NOT NULL,
    actor VARCHAR(120) DEFAULT 'system',
    summary TEXT NOT NULL,
    details TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_type ON activity_logs (event_type);

-- Server Uptime / Downtime Session Tracking
CREATE TABLE IF NOT EXISTS server_sessions (
    session_id VARCHAR(100) PRIMARY KEY,
    started_at TIMESTAMP WITH TIME ZONE NOT NULL,
    last_heartbeat_at TIMESTAMP WITH TIME ZONE NOT NULL,
    stopped_at TIMESTAMP WITH TIME ZONE,
    downtime_seconds INTEGER DEFAULT 0,
    status VARCHAR(50) DEFAULT 'running'
);
