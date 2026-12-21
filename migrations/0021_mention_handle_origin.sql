ALTER TABLE blacklisted_mention_handles
ADD COLUMN origin TEXT NOT NULL DEFAULT 'command' CHECK (origin IN ('command', 'signature'));
