"""
PostgreSQL database layer for the NFL Weather Over/Under Betting module.

Uses the project's `DATABASE_CONN_STRING` environment variable and stores all
NFL Weather tables inside the dedicated `nfl_weather` schema.
"""
from contextlib import contextmanager
import os
import re
import secrets

from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor

load_dotenv()

_SCHEMA_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def get_db_schema() -> str:
    schema = os.environ.get("NFL_WEATHER_DB_SCHEMA", "nfl_weather").strip() or "nfl_weather"
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"Invalid PostgreSQL schema name: {schema!r}")
    return schema


def get_conn_string() -> str:
    load_dotenv()
    conn_str = os.environ.get("DATABASE_CONN_STRING", "").strip()
    if not conn_str:
        raise RuntimeError("DATABASE_CONN_STRING environment variable is not set.")
    return conn_str


def get_connection(conn_string: str | None = None):
    cs = conn_string or get_conn_string()
    conn = psycopg2.connect(cs, cursor_factory=RealDictCursor)
    return conn


@contextmanager
def db_session(conn_string: str | None = None):
    """
    Context manager yielding a `(conn, cur)` pair using RealDictCursor,
    with automatic commit on success and rollback on error.
    """
    conn = get_connection(conn_string)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield conn, cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _schema_ddl(schema: str) -> str:
    return f"""
CREATE SCHEMA IF NOT EXISTS {schema};

CREATE TABLE IF NOT EXISTS {schema}.games (
    game_id          BIGINT PRIMARY KEY,
    season           INTEGER NOT NULL,
    week             INTEGER,
    game_type        TEXT DEFAULT 'REG',
    game_date        TEXT NOT NULL,
    kickoff_utc      TEXT NOT NULL,
    kickoff_ts       BIGINT NOT NULL,
    away_team        TEXT NOT NULL,
    home_team        TEXT NOT NULL,
    away_score       DOUBLE PRECISION,
    home_score       DOUBLE PRECISION,
    total_score      DOUBLE PRECISION,
    indoor_outdoor   TEXT NOT NULL DEFAULT 'Outdoors',
    roof_type        TEXT NOT NULL DEFAULT 'outdoors',
    stadium_id       TEXT,
    venue_name       TEXT,
    venue_lat        DOUBLE PRECISION,
    venue_lon        DOUBLE PRECISION,
    status           TEXT NOT NULL DEFAULT 'scheduled',
    updated_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_nfl_games_kickoff_ts ON {schema}.games(kickoff_ts DESC);
CREATE INDEX IF NOT EXISTS idx_nfl_games_season_week ON {schema}.games(season, week);
CREATE INDEX IF NOT EXISTS idx_nfl_games_status ON {schema}.games(status);

CREATE TABLE IF NOT EXISTS {schema}.odds_snapshots (
    id               SERIAL PRIMARY KEY,
    game_id          BIGINT NOT NULL REFERENCES {schema}.games(game_id) ON DELETE CASCADE,
    horizon          TEXT NOT NULL,
    sportsbook       TEXT NOT NULL,
    total_line       DOUBLE PRECISION NOT NULL,
    over_odds        DOUBLE PRECISION,
    under_odds       DOUBLE PRECISION,
    hours_to_kickoff DOUBLE PRECISION,
    captured_at      TEXT NOT NULL,
    UNIQUE(game_id, horizon, sportsbook)
);

CREATE INDEX IF NOT EXISTS idx_nfl_odds_game_horizon ON {schema}.odds_snapshots(game_id, horizon);

CREATE TABLE IF NOT EXISTS {schema}.weather_snapshots (
    id               SERIAL PRIMARY KEY,
    game_id          BIGINT NOT NULL REFERENCES {schema}.games(game_id) ON DELETE CASCADE,
    horizon          TEXT NOT NULL,
    kickoff_temp_f   DOUBLE PRECISION,
    halftime_temp_f  DOUBLE PRECISION,
    end_temp_f       DOUBLE PRECISION,
    mean_temp_f      DOUBLE PRECISION,
    mean_wind_mph    DOUBLE PRECISION,
    mean_rain_in     DOUBLE PRECISION,
    mean_snow_in     DOUBLE PRECISION,
    hours_to_kickoff DOUBLE PRECISION,
    captured_at      TEXT NOT NULL,
    UNIQUE(game_id, horizon)
);

CREATE INDEX IF NOT EXISTS idx_nfl_weather_game_horizon ON {schema}.weather_snapshots(game_id, horizon);

CREATE TABLE IF NOT EXISTS {schema}.bets (
    id                  SERIAL PRIMARY KEY,
    game_id             BIGINT NOT NULL REFERENCES {schema}.games(game_id) ON DELETE CASCADE,
    model_version       TEXT NOT NULL DEFAULT 'v1',
    strategy            TEXT NOT NULL,
    horizon             TEXT NOT NULL,
    side                TEXT NOT NULL,
    sportsbook          TEXT NOT NULL,
    line                DOUBLE PRECISION NOT NULL,
    american_odds       DOUBLE PRECISION NOT NULL,
    mean_market_line    DOUBLE PRECISION,
    predicted_deviation DOUBLE PRECISION NOT NULL,
    ev_pct              DOUBLE PRECISION,
    pred_wind_mph       DOUBLE PRECISION,
    pred_rain_in        DOUBLE PRECISION,
    pred_snow_in        DOUBLE PRECISION,
    pred_temp_f         DOUBLE PRECISION,
    stake               DOUBLE PRECISION NOT NULL DEFAULT 100.0,
    status              TEXT NOT NULL DEFAULT 'pending',
    pnl                 DOUBLE PRECISION,
    is_historical_cv    INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    settled_at          TEXT,
    UNIQUE(game_id, strategy)
);

CREATE INDEX IF NOT EXISTS idx_nfl_bets_status ON {schema}.bets(status);
CREATE INDEX IF NOT EXISTS idx_nfl_bets_strategy ON {schema}.bets(strategy);
CREATE INDEX IF NOT EXISTS idx_nfl_bets_created ON {schema}.bets(created_at DESC);

CREATE TABLE IF NOT EXISTS {schema}.strategy_evaluations (
    game_id             BIGINT NOT NULL REFERENCES {schema}.games(game_id) ON DELETE CASCADE,
    model_version       TEXT NOT NULL DEFAULT 'v1',
    strategy            TEXT NOT NULL,
    horizon             TEXT NOT NULL,
    evaluated_at        TEXT NOT NULL,
    hours_to_kickoff    DOUBLE PRECISION NOT NULL,
    predicted_deviation DOUBLE PRECISION,
    ev_pct              DOUBLE PRECISION,
    decision            TEXT NOT NULL,
    PRIMARY KEY (game_id, strategy)
);

CREATE TABLE IF NOT EXISTS {schema}.model_runs (
    id                SERIAL PRIMARY KEY,
    ran_at            TEXT NOT NULL,
    model_version     TEXT NOT NULL DEFAULT 'v1',
    horizon           TEXT NOT NULL,
    n_games           INTEGER NOT NULL,
    r2                DOUBLE PRECISION NOT NULL,
    adj_r2            DOUBLE PRECISION NOT NULL,
    f_stat            DOUBLE PRECISION NOT NULL,
    f_pval            DOUBLE PRECISION NOT NULL,
    coefficients_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS {schema}.email_subscribers (
    id                SERIAL PRIMARY KEY,
    email             TEXT NOT NULL UNIQUE,
    name              TEXT DEFAULT '',
    notify_4d         INTEGER NOT NULL DEFAULT 1,
    notify_2d         INTEGER NOT NULL DEFAULT 1,
    active            INTEGER NOT NULL DEFAULT 1,
    unsubscribed      INTEGER NOT NULL DEFAULT 0,
    unsubscribed_at   TEXT,
    unsubscribe_token TEXT UNIQUE,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS {schema}.email_logs (
    id          SERIAL PRIMARY KEY,
    sent_at     TEXT NOT NULL,
    recipient   TEXT NOT NULL,
    subject     TEXT NOT NULL,
    bet_count   INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL,
    provider_id TEXT,
    error       TEXT
);

CREATE TABLE IF NOT EXISTS {schema}.scrape_runs (
    id                 SERIAL PRIMARY KEY,
    started_at         TEXT NOT NULL,
    finished_at        TEXT,
    status             TEXT NOT NULL DEFAULT 'running',
    games_updated      INTEGER DEFAULT 0,
    odds_rows_saved    INTEGER DEFAULT 0,
    weather_rows_saved INTEGER DEFAULT 0,
    new_bets_created   INTEGER DEFAULT 0,
    bets_settled       INTEGER DEFAULT 0,
    message            TEXT
);
"""


def init_db(conn_string: str | None = None) -> None:
    schema = get_db_schema()
    ddl = _schema_ddl(schema)
    with db_session(conn_string) as (_, cur):
        cur.execute(ddl)
        # Idempotent migrations for existing deployments
        cur.execute(f"ALTER TABLE {schema}.bets ADD COLUMN IF NOT EXISTS model_version TEXT NOT NULL DEFAULT 'v1'")
        cur.execute(f"ALTER TABLE {schema}.bets ADD COLUMN IF NOT EXISTS ev_pct DOUBLE PRECISION")
        cur.execute(f"CREATE INDEX IF NOT EXISTS idx_nfl_bets_model_version ON {schema}.bets(model_version)")
        cur.execute(f"UPDATE {schema}.bets SET model_version = 'v2' WHERE strategy LIKE 'v2_%' AND model_version != 'v2'")

        cur.execute(f"ALTER TABLE {schema}.strategy_evaluations ADD COLUMN IF NOT EXISTS model_version TEXT NOT NULL DEFAULT 'v1'")
        cur.execute(f"ALTER TABLE {schema}.strategy_evaluations ADD COLUMN IF NOT EXISTS ev_pct DOUBLE PRECISION")
        cur.execute(f"UPDATE {schema}.strategy_evaluations SET model_version = 'v2' WHERE strategy LIKE 'v2_%' AND model_version != 'v2'")

        cur.execute(f"ALTER TABLE {schema}.model_runs ADD COLUMN IF NOT EXISTS model_version TEXT NOT NULL DEFAULT 'v1'")

        cur.execute(f"ALTER TABLE {schema}.email_subscribers ADD COLUMN IF NOT EXISTS unsubscribed INTEGER NOT NULL DEFAULT 0")
        cur.execute(f"ALTER TABLE {schema}.email_subscribers ADD COLUMN IF NOT EXISTS unsubscribed_at TEXT")
        cur.execute(f"ALTER TABLE {schema}.email_subscribers ADD COLUMN IF NOT EXISTS unsubscribe_token TEXT")
        cur.execute(
            f"""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_email_sub_unsub_token
            ON {schema}.email_subscribers(unsubscribe_token)
            WHERE unsubscribe_token IS NOT NULL
            """
        )
        # Backfill unsubscribe tokens for any existing subscribers
        cur.execute(f"SELECT id FROM {schema}.email_subscribers WHERE unsubscribe_token IS NULL OR unsubscribe_token = ''")
        missing = cur.fetchall()
        for row in missing:
            cur.execute(
                f"UPDATE {schema}.email_subscribers SET unsubscribe_token = %s WHERE id = %s",
                (secrets.token_urlsafe(32), row["id"]),
            )
