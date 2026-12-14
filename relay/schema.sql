CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('donor', 'charity', 'admin')),
    approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0, 1)),
    area TEXT NOT NULL,
    categories TEXT NOT NULL DEFAULT '',
    max_units INTEGER NOT NULL DEFAULT 0 CHECK (max_units >= 0),
    available_from INTEGER NOT NULL DEFAULT 0,
    available_until INTEGER NOT NULL DEFAULT 1440,
    CHECK (available_from >= 0 AND available_until <= 1440 AND available_from < available_until)
);
CREATE TABLE IF NOT EXISTS donations (
    id TEXT PRIMARY KEY,
    donor_id TEXT NOT NULL REFERENCES accounts(id),
    title TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('bakery', 'pantry')),
    units INTEGER NOT NULL CHECK (units > 0),
    starts_at BIGINT NOT NULL,
    ends_at BIGINT NOT NULL,
    details TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued', 'offered', 'accepted', 'collected', 'expired')),
    collected_units INTEGER CHECK (collected_units > 0 AND collected_units <= units),
    created_at BIGINT NOT NULL,
    CHECK (starts_at < ends_at),
    CHECK ((state = 'collected' AND collected_units IS NOT NULL)
        OR (state <> 'collected' AND collected_units IS NULL))
);
CREATE TABLE IF NOT EXISTS offers (
    id TEXT PRIMARY KEY,
    donation_id TEXT NOT NULL REFERENCES donations(id),
    charity_id TEXT NOT NULL REFERENCES accounts(id),
    state TEXT NOT NULL CHECK (state IN ('pending', 'accepted', 'declined', 'expired', 'collected')),
    created_at BIGINT NOT NULL,
    expires_at BIGINT NOT NULL,
    UNIQUE (donation_id, charity_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_offer ON offers(donation_id)
    WHERE state IN ('pending', 'accepted');
CREATE INDEX IF NOT EXISTS donation_donor ON donations(donor_id, created_at);
CREATE INDEX IF NOT EXISTS donation_work ON donations(state, created_at);
CREATE INDEX IF NOT EXISTS offer_charity ON offers(charity_id, created_at);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    donation_id TEXT NOT NULL REFERENCES donations(id),
    actor_id TEXT REFERENCES accounts(id),
    occurred_at BIGINT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_donation ON events(donation_id, occurred_at);
CREATE TABLE IF NOT EXISTS transition_lock (
    id INTEGER PRIMARY KEY,
    CHECK (id = 1)
);
INSERT INTO transition_lock(id) VALUES (1) ON CONFLICT DO NOTHING;
