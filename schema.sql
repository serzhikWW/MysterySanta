-- Схема БД «Тайный Санта». Выполняется при каждом старте приложения,
-- поэтому все объекты создаются через IF NOT EXISTS.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    display_name  TEXT    NOT NULL,
    password_hash TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS "groups" (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title         TEXT    NOT NULL,
    budget        TEXT    NOT NULL DEFAULT '',
    exchange_date TEXT    NOT NULL,                       -- YYYY-MM-DD
    invite_token  TEXT    NOT NULL UNIQUE,
    status        TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'drawn')),
    created_at    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS memberships (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id  INTEGER NOT NULL REFERENCES "groups"(id) ON DELETE CASCADE,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    wishes    TEXT    NOT NULL DEFAULT '',
    joined_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (group_id, user_id)
);

-- Пара хранится нормализованной: user_a_id < user_b_id. Действует в обе стороны.
CREATE TABLE IF NOT EXISTS exclusions (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id  INTEGER NOT NULL REFERENCES "groups"(id) ON DELETE CASCADE,
    user_a_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_b_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    CHECK (user_a_id < user_b_id),
    UNIQUE (group_id, user_a_id, user_b_id)
);

CREATE TABLE IF NOT EXISTS assignments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id     INTEGER NOT NULL REFERENCES "groups"(id) ON DELETE CASCADE,
    santa_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    CHECK (santa_id <> recipient_id),
    UNIQUE (group_id, santa_id),
    UNIQUE (group_id, recipient_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id     INTEGER NOT NULL REFERENCES "groups"(id) ON DELETE CASCADE,
    santa_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    from_santa   INTEGER NOT NULL CHECK (from_santa IN (0, 1)),
    text         TEXT    NOT NULL,
    created_at   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_memberships_user ON memberships(user_id);
CREATE INDEX IF NOT EXISTS idx_messages_thread  ON messages(group_id, santa_id, recipient_id);
