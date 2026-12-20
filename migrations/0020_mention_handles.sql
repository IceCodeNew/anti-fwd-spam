CREATE TABLE blacklisted_mention_handles (
    bot_id INTEGER NOT NULL,
    handle TEXT NOT NULL,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (bot_id, handle)
);
