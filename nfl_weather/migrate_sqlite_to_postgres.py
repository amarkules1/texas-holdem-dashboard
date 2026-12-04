"""
One-time / idempotent migration script to copy all data from the standalone
`nfl-weather-app/db_data/nfl_weather_bets.sqlite` database into this project's
PostgreSQL database (`nfl_weather` schema).

Usage:
  python -m nfl_weather.migrate_sqlite_to_postgres
  python -m nfl_weather.migrate_sqlite_to_postgres --sqlite-path nfl-weather-app/db_data/nfl_weather_bets.sqlite
  python -m nfl_weather.migrate_sqlite_to_postgres --force
"""
import argparse
import os
import sqlite3

from psycopg2.extras import execute_values

from nfl_weather.db import db_session, get_db_schema, init_db

TABLES_IN_ORDER = [
    (
        "games",
        [
            "game_id", "season", "week", "game_type", "game_date", "kickoff_utc",
            "kickoff_ts", "away_team", "home_team", "away_score", "home_score",
            "total_score", "indoor_outdoor", "roof_type", "stadium_id", "venue_name",
            "venue_lat", "venue_lon", "status", "updated_at",
        ],
        "ON CONFLICT (game_id) DO NOTHING",
        False,
    ),
    (
        "odds_snapshots",
        [
            "id", "game_id", "horizon", "sportsbook", "total_line", "over_odds",
            "under_odds", "hours_to_kickoff", "captured_at",
        ],
        "ON CONFLICT (game_id, horizon, sportsbook) DO NOTHING",
        True,
    ),
    (
        "weather_snapshots",
        [
            "id", "game_id", "horizon", "kickoff_temp_f", "halftime_temp_f",
            "end_temp_f", "mean_temp_f", "mean_wind_mph", "mean_rain_in",
            "mean_snow_in", "hours_to_kickoff", "captured_at",
        ],
        "ON CONFLICT (game_id, horizon) DO NOTHING",
        True,
    ),
    (
        "bets",
        [
            "id", "game_id", "strategy", "horizon", "side", "sportsbook", "line",
            "american_odds", "mean_market_line", "predicted_deviation",
            "pred_wind_mph", "pred_rain_in", "pred_snow_in", "pred_temp_f",
            "stake", "status", "pnl", "is_historical_cv", "created_at", "settled_at",
        ],
        "ON CONFLICT (game_id, strategy) DO NOTHING",
        True,
    ),
    (
        "strategy_evaluations",
        [
            "game_id", "strategy", "horizon", "evaluated_at",
            "hours_to_kickoff", "predicted_deviation", "decision",
        ],
        "ON CONFLICT (game_id, strategy) DO NOTHING",
        False,
    ),
    (
        "model_runs",
        [
            "id", "ran_at", "horizon", "n_games", "r2", "adj_r2",
            "f_stat", "f_pval", "coefficients_json",
        ],
        "ON CONFLICT (id) DO NOTHING",
        True,
    ),
    (
        "email_subscribers",
        [
            "id", "email", "name", "notify_4d", "notify_2d", "active", "created_at",
        ],
        "ON CONFLICT (email) DO NOTHING",
        True,
    ),
    (
        "email_logs",
        [
            "id", "sent_at", "recipient", "subject", "bet_count",
            "status", "provider_id", "error",
        ],
        "ON CONFLICT (id) DO NOTHING",
        True,
    ),
    (
        "scrape_runs",
        [
            "id", "started_at", "finished_at", "status", "games_updated",
            "odds_rows_saved", "weather_rows_saved", "new_bets_created",
            "bets_settled", "message",
        ],
        "ON CONFLICT (id) DO NOTHING",
        True,
    ),
]


def migrate(sqlite_path: str, force: bool = False) -> None:
    if not os.path.isfile(sqlite_path):
        raise FileNotFoundError(f"SQLite file not found: {sqlite_path}")

    init_db()
    sc = get_db_schema()

    sconn = sqlite3.connect(sqlite_path)
    sconn.row_factory = sqlite3.Row
    scur = sconn.cursor()

    try:
        with db_session() as (_, pcur):
            if force:
                print(f"[migrate] --force enabled: truncating all tables in schema '{sc}'...")
                pcur.execute(
                    f"""
                    TRUNCATE TABLE
                        {sc}.bets,
                        {sc}.strategy_evaluations,
                        {sc}.odds_snapshots,
                        {sc}.weather_snapshots,
                        {sc}.model_runs,
                        {sc}.email_subscribers,
                        {sc}.email_logs,
                        {sc}.scrape_runs,
                        {sc}.games
                    RESTART IDENTITY CASCADE
                    """
                )

            for table, cols, conflict_clause, has_serial_id in TABLES_IN_ORDER:
                col_list = ", ".join(cols)
                src_rows = scur.execute(f"SELECT {col_list} FROM {table}").fetchall()
                tuples = [tuple(r[c] for c in cols) for r in src_rows]

                if tuples:
                    sql = f"INSERT INTO {sc}.{table} ({col_list}) VALUES %s {conflict_clause}"
                    execute_values(pcur, sql, tuples, page_size=1000)

                if has_serial_id:
                    pcur.execute(
                        f"""
                        SELECT setval(
                            pg_get_serial_sequence('{sc}.{table}', 'id'),
                            COALESCE((SELECT MAX(id) FROM {sc}.{table}), 1),
                            (SELECT COUNT(*) > 0 FROM {sc}.{table})
                        )
                        """
                    )

                pcur.execute(f"SELECT COUNT(*) AS cnt FROM {sc}.{table}")
                pg_cnt = pcur.fetchone()["cnt"]
                print(f"[migrate] {sc}.{table}: sqlite={len(tuples)}, postgres={pg_cnt}")
    finally:
        sconn.close()

    print("[migrate] Done!")


if __name__ == "__main__":
    default_sqlite = os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "nfl-weather-app",
            "db_data",
            "nfl_weather_bets.sqlite",
        )
    )
    parser = argparse.ArgumentParser(description="Migrate NFL Weather SQLite data to PostgreSQL.")
    parser.add_argument("--sqlite-path", default=default_sqlite)
    parser.add_argument("--force", action="store_true", help="Truncate PostgreSQL nfl_weather tables before migrating.")
    args = parser.parse_args()
    migrate(args.sqlite_path, force=args.force)
