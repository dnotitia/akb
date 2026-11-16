-- AI connection registry: one row per (account, AI client credential) seen at
-- the MCP boundary. `client_key` is the OAuth access token's authorized party
-- (`azp`) or the PAT's token id. No IP address and no request content.
CREATE TABLE IF NOT EXISTS ai_connections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    auth_kind TEXT NOT NULL CHECK (auth_kind IN ('oauth', 'pat')),
    client_key TEXT NOT NULL CHECK (char_length(client_key) BETWEEN 1 AND 255),
    -- A revoked PAT removes its connection: nothing can connect with it again.
    token_id UUID REFERENCES tokens(id) ON DELETE CASCADE,
    client_name TEXT CHECK (client_name IS NULL OR char_length(client_name) <= 128),
    client_version TEXT CHECK (client_version IS NULL OR char_length(client_version) <= 64),
    -- When client_name/client_version were reported. Replicas write out of
    -- order, so reported info replaces stored info only when it is not older.
    client_seen_at TIMESTAMPTZ,
    user_agent TEXT CHECK (user_agent IS NULL OR char_length(user_agent) <= 256),
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT ai_connections_identity UNIQUE (user_id, auth_kind, client_key),
    CONSTRAINT ai_connections_pat_token CHECK (
        (auth_kind = 'pat' AND token_id IS NOT NULL AND client_key = token_id::text)
        OR (auth_kind = 'oauth' AND token_id IS NULL)
    ),
    CONSTRAINT ai_connections_seen_order CHECK (first_seen_at <= last_seen_at),
    CONSTRAINT ai_connections_client_seen CHECK (
        (client_name IS NULL AND client_version IS NULL AND client_seen_at IS NULL)
        OR (client_name IS NOT NULL AND client_seen_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS ai_connections_user_recent
    ON ai_connections (user_id, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS ai_connections_token
    ON ai_connections (token_id) WHERE token_id IS NOT NULL;

-- What a notice was about when it was created, kept with the notice. A
-- first-connection notice names the app as it introduced itself; the
-- connection's current name can change later (a shared PAT) or vanish (a
-- revoked PAT), and neither may rewrite a delivered notice. Fresh installs get
-- the column from init.sql's CREATE TABLE; this adds it to existing ones.
ALTER TABLE user_notifications ADD COLUMN IF NOT EXISTS subject_label TEXT;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'user_notifications'::regclass AND conname = 'user_notifications_subject_label_length') THEN
        ALTER TABLE user_notifications ADD CONSTRAINT user_notifications_subject_label_length
        CHECK (subject_label IS NULL OR char_length(subject_label) <= 128);
    END IF;
END $$;
