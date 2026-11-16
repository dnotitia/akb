-- Follows migration 135 (AI connection registry). Kept separate so a database
-- that already applied 135 still receives these changes.
--
-- When client_name/client_version were reported. Replicas write out of order,
-- so reported info replaces stored info only when it is not older.
ALTER TABLE ai_connections ADD COLUMN IF NOT EXISTS client_seen_at TIMESTAMPTZ;
UPDATE ai_connections SET client_seen_at = last_seen_at
 WHERE client_name IS NOT NULL AND client_seen_at IS NULL;

-- What a notice was about when it was created, kept with the notice. A
-- first-connection notice names the app as it introduced itself; the
-- connection's current name can change later (a shared PAT) or vanish (a
-- revoked PAT), and neither may rewrite a delivered notice.
ALTER TABLE user_notifications ADD COLUMN IF NOT EXISTS subject_label TEXT;

-- NOT VALID: enforced for every new or updated row, without scanning the
-- existing rows while the table lock is held. Fresh installations get both
-- constraints, validated, from init.sql's CREATE TABLE.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'ai_connections'::regclass AND conname = 'ai_connections_client_seen') THEN
        ALTER TABLE ai_connections ADD CONSTRAINT ai_connections_client_seen CHECK (
            (client_name IS NULL AND client_version IS NULL AND client_seen_at IS NULL)
            OR (client_name IS NOT NULL AND client_seen_at IS NOT NULL)) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'user_notifications'::regclass AND conname = 'user_notifications_subject_label_length') THEN
        ALTER TABLE user_notifications ADD CONSTRAINT user_notifications_subject_label_length
        CHECK (subject_label IS NULL OR char_length(subject_label) <= 128) NOT VALID;
    END IF;
END $$;
