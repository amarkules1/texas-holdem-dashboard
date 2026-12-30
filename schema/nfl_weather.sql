CREATE SCHEMA IF NOT EXISTS nfl_weather;

CREATE TABLE IF NOT EXISTS nfl_weather.games (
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

CREATE INDEX IF NOT EXISTS idx_nfl_games_kickoff_ts ON nfl_weather.games(kickoff_ts DESC);
CREATE INDEX IF NOT EXISTS idx_nfl_games_season_week ON nfl_weather.games(season, week);
CREATE INDEX IF NOT EXISTS idx_nfl_games_status ON nfl_weather.games(status);

CREATE TABLE IF NOT EXISTS nfl_weather.odds_snapshots (
    id               SERIAL PRIMARY KEY,
    game_id          BIGINT NOT NULL REFERENCES nfl_weather.games(game_id) ON DELETE CASCADE,
    horizon          TEXT NOT NULL,          -- '4d', '2d', 'latest', 'close'
    sportsbook       TEXT NOT NULL,          -- MGCB MI sportsbook slug
    total_line       DOUBLE PRECISION NOT NULL,
    over_odds        DOUBLE PRECISION,
    under_odds       DOUBLE PRECISION,
    hours_to_kickoff DOUBLE PRECISION,
    captured_at      TEXT NOT NULL,
    UNIQUE(game_id, horizon, sportsbook)
);

CREATE INDEX IF NOT EXISTS idx_nfl_odds_game_horizon ON nfl_weather.odds_snapshots(game_id, horizon);

CREATE TABLE IF NOT EXISTS nfl_weather.weather_snapshots (
    id               SERIAL PRIMARY KEY,
    game_id          BIGINT NOT NULL REFERENCES nfl_weather.games(game_id) ON DELETE CASCADE,
    horizon          TEXT NOT NULL,          -- '4d', '2d', 'latest', 'actual'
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

CREATE INDEX IF NOT EXISTS idx_nfl_weather_game_horizon ON nfl_weather.weather_snapshots(game_id, horizon);

CREATE TABLE IF NOT EXISTS nfl_weather.bets (
    id                  SERIAL PRIMARY KEY,
    game_id             BIGINT NOT NULL REFERENCES nfl_weather.games(game_id) ON DELETE CASCADE,
    model_version       TEXT NOT NULL DEFAULT 'v1', -- 'v1' | 'v2'
    strategy            TEXT NOT NULL,       -- V1: '4d_under_0.5' | '2d_both_0.5'; V2: 'v2_4d_under' | 'v2_2d_under'
    horizon             TEXT NOT NULL,       -- '4d' | '2d'
    side                TEXT NOT NULL,       -- 'Under' | 'Over'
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
    status              TEXT NOT NULL DEFAULT 'pending',  -- 'pending' | 'won' | 'lost' | 'push'
    pnl                 DOUBLE PRECISION,
    is_historical_cv    INTEGER NOT NULL DEFAULT 0,       -- 1 = seeded LOSO-CV historical bet, 0 = live production bet
    created_at          TEXT NOT NULL,
    settled_at          TEXT,
    UNIQUE(game_id, strategy)
);

ALTER TABLE nfl_weather.bets ADD COLUMN IF NOT EXISTS model_version TEXT NOT NULL DEFAULT 'v1';
ALTER TABLE nfl_weather.bets ADD COLUMN IF NOT EXISTS ev_pct DOUBLE PRECISION;
CREATE INDEX IF NOT EXISTS idx_nfl_bets_model_version ON nfl_weather.bets(model_version);
CREATE INDEX IF NOT EXISTS idx_nfl_bets_status ON nfl_weather.bets(status);
CREATE INDEX IF NOT EXISTS idx_nfl_bets_strategy ON nfl_weather.bets(strategy);
CREATE INDEX IF NOT EXISTS idx_nfl_bets_created ON nfl_weather.bets(created_at DESC);

CREATE TABLE IF NOT EXISTS nfl_weather.strategy_evaluations (
    game_id             BIGINT NOT NULL REFERENCES nfl_weather.games(game_id) ON DELETE CASCADE,
    model_version       TEXT NOT NULL DEFAULT 'v1', -- 'v1' | 'v2'
    strategy            TEXT NOT NULL,       -- V1: '4d_under_0.5' | '2d_both_0.5'; V2: 'v2_4d_under' | 'v2_2d_under'
    horizon             TEXT NOT NULL,       -- '4d' | '2d'
    evaluated_at        TEXT NOT NULL,
    hours_to_kickoff    DOUBLE PRECISION NOT NULL,
    predicted_deviation DOUBLE PRECISION,
    ev_pct              DOUBLE PRECISION,
    decision            TEXT NOT NULL,       -- 'bet' | 'no_bet'
    PRIMARY KEY (game_id, strategy)
);

CREATE TABLE IF NOT EXISTS nfl_weather.model_runs (
    id                SERIAL PRIMARY KEY,
    ran_at            TEXT NOT NULL,
    model_version     TEXT NOT NULL DEFAULT 'v1', -- 'v1' | 'v2'
    horizon           TEXT NOT NULL,
    n_games           INTEGER NOT NULL,
    r2                DOUBLE PRECISION NOT NULL,
    adj_r2            DOUBLE PRECISION NOT NULL,
    f_stat            DOUBLE PRECISION NOT NULL,
    f_pval            DOUBLE PRECISION NOT NULL,
    coefficients_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nfl_weather.email_subscribers (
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

CREATE TABLE IF NOT EXISTS nfl_weather.email_logs (
    id          SERIAL PRIMARY KEY,
    sent_at     TEXT NOT NULL,
    recipient   TEXT NOT NULL,
    subject     TEXT NOT NULL,
    bet_count   INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL,
    provider_id TEXT,
    error       TEXT
);

CREATE TABLE IF NOT EXISTS nfl_weather.scrape_runs (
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
