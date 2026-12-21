CREATE TABLE signature_mention_handles (
    bot_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    handle TEXT NOT NULL,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (bot_id, chat_id, handle)
);
