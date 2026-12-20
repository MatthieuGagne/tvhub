CREATE TABLE IF NOT EXISTS film (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER UNIQUE,
    justwatch_id TEXT UNIQUE,
    letterboxd_slug TEXT UNIQUE,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS service (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    roku_channel_id TEXT,
    subscribed INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 1000
);
CREATE TABLE IF NOT EXISTS content_link (
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT NOT NULL REFERENCES service(id),
    content_id TEXT NOT NULL,
    media_type TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('auto', 'manual')),
    verified_at TEXT,
    PRIMARY KEY (film_id, service_id, source)
);
CREATE TABLE IF NOT EXISTS diary_entry (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    watched_date TEXT NOT NULL,
    rating REAL,
    liked INTEGER NOT NULL DEFAULT 0,
    rewatch INTEGER NOT NULL DEFAULT 0,
    review_text TEXT,
    tags TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('app', 'letterboxd')),
    lb_sync_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (lb_sync_state IN ('pending', 'syncing', 'synced', 'failed', 'dirty', 'deleted')),
    lb_entry_id TEXT,
    lb_claimed_at TEXT,
    lb_synced_at TEXT,
    lb_error TEXT
);
CREATE TABLE IF NOT EXISTS play_session (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT NOT NULL REFERENCES service(id),
    plan TEXT NOT NULL CHECK (plan IN ('deep_link', 'search', 'open')),
    status TEXT NOT NULL CHECK (status IN ('playing', 'finished', 'unfinished', 'not_watched')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    last_position_s INTEGER,
    duration_s INTEGER,
    launch_check TEXT NOT NULL CHECK (launch_check IN ('pending', 'ok', 'failed')),
    diary_entry_id INTEGER REFERENCES diary_entry(id)
);
CREATE TABLE IF NOT EXISTS playlist (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    source TEXT NOT NULL CHECK (source IN ('local', 'letterboxd')),
    source_url TEXT,
    imported_at TEXT,
    remove_when_watched INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS playlist_entry (
    playlist_id INTEGER NOT NULL REFERENCES playlist(id),
    film_id INTEGER NOT NULL REFERENCES film(id),
    position INTEGER NOT NULL,
    added_at TEXT NOT NULL,
    note TEXT,
    PRIMARY KEY (playlist_id, film_id)
);

CREATE TABLE IF NOT EXISTS toutv_title (
    kind TEXT NOT NULL CHECK (kind IN ('film', 'serie')),
    slug TEXT NOT NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    info TEXT NOT NULL,
    tier TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (kind, slug)
);
DROP TABLE IF EXISTS toutv_film;
CREATE TABLE IF NOT EXISTS recommendation_batch (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
    model TEXT,
    error TEXT,
    note TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_item (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES recommendation_batch(id),
    position INTEGER NOT NULL,
    film_id INTEGER NOT NULL REFERENCES film(id),
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    available TEXT,
    source TEXT NOT NULL CHECK (source IN ('llm', 'letterboxd', 'tmdb', 'both')),
    score REAL NOT NULL,
    pool_score REAL,
    llm_confidence REAL,
    reason TEXT NOT NULL DEFAULT '',
    feedback TEXT CHECK (feedback IN ('seen', 'not_seen', 'dismissed')),
    feedback_at TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_exclusion (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    kind TEXT NOT NULL CHECK (kind IN ('seen', 'not_seen', 'dismissed', 'shown')),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE TABLE IF NOT EXISTS seen_film (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    source TEXT NOT NULL,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_session_answer (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    status TEXT NOT NULL CHECK (status IN ('seen', 'abandoned', 'vague', 'not_seen', 'want')),
    answered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
INSERT INTO schema_version (version) VALUES (1);
