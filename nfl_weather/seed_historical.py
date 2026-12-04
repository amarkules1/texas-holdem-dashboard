"""
Idempotent historical database seeder for PostgreSQL (`nfl_weather` schema):
Imports the 8-season (2019–2026) Michigan sportsbook games, per-book Over/Under
snapshots (4d & 2d actual lines and American odds), time-matched forecasted & actual
weather snapshots, and Leave-One-Season-Out CV (LOSO-CV) historical bets for
`4d_under_0.5` and `2d_both_0.5` into PostgreSQL.

Usage:
  python -m nfl_weather.seed_historical --games-csv <path> --snaps-csv <path>
"""
import argparse
import os

import numpy as np
import pandas as pd
from psycopg2.extras import execute_values

from nfl_weather.db import db_session, get_db_schema, init_db
from nfl_weather.model import (
    DEFAULT_STAKE,
    THRESHOLD,
    evaluate_and_update_bets_and_models,
    grade_bet,
    select_best_book,
    utc_now_iso,
)
from nfl_weather.venues import norm_sportsbook


def _safe_float(v):
    if v is None or pd.isna(v):
        return None
    try:
        f = float(v)
        return f if np.isfinite(f) else None
    except Exception:
        return None


def _safe_int(v):
    if v is None or pd.isna(v):
        return None
    try:
        return int(float(v))
    except Exception:
        return None


def _mean_3(row, cols):
    vals = [_safe_float(row.get(c)) for c in cols]
    vals = [x for x in vals if x is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def seed_database(games_csv: str, snaps_csv: str, conn_string: str | None = None, force: bool = False):
    init_db(conn_string)
    sc = get_db_schema()

    with db_session(conn_string) as (_, cur):
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {sc}.games")
        existing_games = cur.fetchone()["cnt"]
        if existing_games > 100 and not force:
            print(f"[seed] Schema '{sc}' already contains {existing_games} games. Skipping seed (pass --force to re-seed).")
            return
        if force:
            cur.execute(
                f"TRUNCATE TABLE {sc}.bets, {sc}.strategy_evaluations, {sc}.odds_snapshots, "
                f"{sc}.weather_snapshots, {sc}.games RESTART IDENTITY CASCADE"
            )

    if not os.path.isfile(games_csv) or not os.path.isfile(snaps_csv):
        raise FileNotFoundError(f"Missing processed CSV files:\n  {games_csv}\n  {snaps_csv}")

    print("[seed] Loading historical CSVs...")
    gdf = pd.read_csv(games_csv, low_memory=False)
    sdf = pd.read_csv(snaps_csv, low_memory=False)
    sdf["sportsbook_slug"] = sdf["sportsbook"].apply(norm_sportsbook)
    sdf = sdf[(sdf["market_type"] == "total") & (sdf["sportsbook_slug"].notna())].copy()

    now_iso = utc_now_iso()
    print(f"[seed] Importing {len(gdf)} games and {len(sdf)} MI sportsbook total snapshot rows into PostgreSQL schema '{sc}'...")

    game_records = []
    weather_records = []
    for _, row in gdf.iterrows():
        gid = _safe_int(row["sbr_game_id"])
        if gid is None:
            continue
        tot_score = _safe_float(row.get("total_score"))
        status = "final" if tot_score is not None else "scheduled"
        io_label = str(row.get("indoor_outdoor") or "Outdoors")
        roof = str(row.get("roof_type") or ("dome" if io_label == "Indoors" else "outdoors"))

        game_records.append((
            gid,
            _safe_int(row.get("season")) or 2024,
            _safe_int(row.get("week")),
            str(row.get("game_type") or "REG"),
            str(row.get("game_date") or "")[:10],
            str(row.get("kickoff_utc") or ""),
            _safe_int(row.get("kickoff_ts")) or 0,
            str(row.get("away_team") or ""),
            str(row.get("home_team") or ""),
            _safe_float(row.get("away_score")),
            _safe_float(row.get("home_score")),
            tot_score,
            io_label,
            roof,
            str(row.get("stadium_id") or ""),
            str(row.get("venue_name") or ""),
            _safe_float(row.get("venue_lat")),
            _safe_float(row.get("venue_lon")),
            status,
            now_iso,
        ))

        if status != "final":
            continue

        for h, h_hrs in [("4d", 96.0), ("2d", 48.0), ("actual", 0.0)]:
            if h == "actual":
                prefix = "actual"
                m_temp = _safe_float(row.get("game_mean_actual_temp_f")) or _mean_3(row, [f"{s}_actual_temp_f" for s in ("kickoff", "halftime", "end")])
                m_wind = _safe_float(row.get("game_mean_actual_wind_mph")) or _mean_3(row, [f"{s}_actual_wind_mph" for s in ("kickoff", "halftime", "end")])
                m_rain = _safe_float(row.get("game_mean_actual_rain_in")) or _mean_3(row, [f"{s}_actual_rain_in" for s in ("kickoff", "halftime", "end")])
                m_snow = _safe_float(row.get("game_mean_actual_snow_in")) or _mean_3(row, [f"{s}_actual_snow_in" for s in ("kickoff", "halftime", "end")])
            else:
                prefix = f"pred_{h}"
                m_temp = _mean_3(row, [f"{s}_{prefix}_temp_f" for s in ("kickoff", "halftime", "end")])
                m_wind = _mean_3(row, [f"{s}_{prefix}_wind_mph" for s in ("kickoff", "halftime", "end")])
                m_rain = _mean_3(row, [f"{s}_{prefix}_rain_in" for s in ("kickoff", "halftime", "end")])
                m_snow = _mean_3(row, [f"{s}_{prefix}_snow_in" for s in ("kickoff", "halftime", "end")])

            if m_temp is None and m_wind is None:
                continue

            weather_records.append((
                gid, h,
                _safe_float(row.get(f"kickoff_{prefix}_temp_f")),
                _safe_float(row.get(f"halftime_{prefix}_temp_f")),
                _safe_float(row.get(f"end_{prefix}_temp_f")),
                m_temp, m_wind, m_rain, m_snow,
                h_hrs, now_iso,
            ))

    odds_records = []
    final_gids = {r[0] for r in game_records if r[18] == "final"}
    for _, row in sdf.iterrows():
        gid = _safe_int(row["sbr_game_id"])
        if gid not in final_gids:
            continue
        book = str(row["sportsbook_slug"]).strip().lower()
        for h, h_hrs in [("4d", 96.0), ("2d", 48.0), ("kickoff", 0.0)]:
            line = _safe_float(row.get(f"line_{h}"))
            if line is None:
                continue
            oa = _safe_float(row.get(f"odds_a_{h}"))
            ob = _safe_float(row.get(f"odds_b_{h}"))
            h_db = "close" if h == "kickoff" else h
            odds_records.append((gid, h_db, book, line, oa, ob, h_hrs, now_iso))

    with db_session(conn_string) as (_, cur):
        execute_values(
            cur,
            f"""
            INSERT INTO {sc}.games (
                game_id, season, week, game_type, game_date, kickoff_utc, kickoff_ts,
                away_team, home_team, away_score, home_score, total_score,
                indoor_outdoor, roof_type, stadium_id, venue_name, venue_lat, venue_lon,
                status, updated_at
            ) VALUES %s
            ON CONFLICT (game_id) DO NOTHING
            """,
            game_records,
            page_size=1000,
        )
        execute_values(
            cur,
            f"""
            INSERT INTO {sc}.weather_snapshots (
                game_id, horizon, kickoff_temp_f, halftime_temp_f, end_temp_f,
                mean_temp_f, mean_wind_mph, mean_rain_in, mean_snow_in,
                hours_to_kickoff, captured_at
            ) VALUES %s
            ON CONFLICT (game_id, horizon) DO NOTHING
            """,
            weather_records,
            page_size=1000,
        )
        execute_values(
            cur,
            f"""
            INSERT INTO {sc}.odds_snapshots (
                game_id, horizon, sportsbook, total_line, over_odds, under_odds,
                hours_to_kickoff, captured_at
            ) VALUES %s
            ON CONFLICT (game_id, horizon, sportsbook) DO NOTHING
            """,
            odds_records,
            page_size=1000,
        )

    print("[seed] Computing Leave-One-Season-Out CV historical bets for 4d_under_0.5 and 2d_both_0.5...")
    hist_bets_to_insert = []
    with db_session(conn_string) as (_, cur):
        for strat_name, horizon, allow_under, allow_over in [
            ("4d_under_0.5", "4d", True, False),
            ("2d_both_0.5", "2d", True, True),
        ]:
            cur.execute(
                f"""
                SELECT
                    g.game_id, g.season, g.kickoff_utc, g.total_score,
                    o.mean_line,
                    w.mean_wind_mph, w.mean_rain_in, w.mean_snow_in, w.mean_temp_f
                FROM {sc}.games g
                JOIN (
                    SELECT game_id, AVG(total_line) AS mean_line
                    FROM {sc}.odds_snapshots
                    WHERE horizon = %s
                    GROUP BY game_id
                ) o ON o.game_id = g.game_id
                JOIN {sc}.weather_snapshots w ON w.game_id = g.game_id AND w.horizon = %s
                WHERE g.indoor_outdoor = 'Outdoors'
                  AND g.total_score IS NOT NULL
                  AND o.mean_line IS NOT NULL
                  AND w.mean_wind_mph IS NOT NULL
                  AND w.mean_rain_in IS NOT NULL
                  AND w.mean_snow_in IS NOT NULL
                  AND w.mean_temp_f IS NOT NULL
                ORDER BY g.kickoff_ts ASC
                """,
                (horizon, horizon),
            )
            rows = [dict(r) for r in cur.fetchall()]
            if not rows:
                continue

            X = np.array(
                [[1.0, r["mean_wind_mph"], r["mean_rain_in"], r["mean_snow_in"], r["mean_temp_f"]] for r in rows],
                dtype=np.float64,
            )
            y = np.array([float(r["total_score"]) - float(r["mean_line"]) for r in rows], dtype=np.float64)
            seasons = np.array([int(r["season"]) for r in rows])

            pred_dev = np.zeros(len(rows), dtype=np.float64)
            for yr in np.unique(seasons):
                tr = seasons != yr
                te = seasons == yr
                b_tr, _, _, _ = np.linalg.lstsq(X[tr], y[tr], rcond=None)
                pred_dev[te] = X[te] @ b_tr

            book_map = {}
            cur.execute(
                f"SELECT game_id, sportsbook, total_line, over_odds, under_odds FROM {sc}.odds_snapshots WHERE horizon = %s",
                (horizon,),
            )
            for orow in cur.fetchall():
                book_map.setdefault(orow["game_id"], []).append(dict(orow))

            for i, r in enumerate(rows):
                pd_val = float(pred_dev[i])
                side = None
                if allow_under and pd_val <= -THRESHOLD:
                    side = "Under"
                elif allow_over and pd_val >= THRESHOLD:
                    side = "Over"
                if not side:
                    continue

                o_rows = book_map.get(r["game_id"]) or []
                best = select_best_book(o_rows, side)
                if not best:
                    continue

                st, pnl = grade_bet(side, best["line"], best["american_odds"], float(r["total_score"]), DEFAULT_STAKE)
                hist_bets_to_insert.append((
                    r["game_id"], strat_name, horizon, side,
                    best["sportsbook"], best["line"], best["american_odds"],
                    round(float(r["mean_line"]), 2), round(pd_val, 4),
                    round(float(r["mean_wind_mph"]), 2),
                    round(float(r["mean_rain_in"]), 4),
                    round(float(r["mean_snow_in"]), 4),
                    round(float(r["mean_temp_f"]), 2),
                    DEFAULT_STAKE, st, pnl, 1,
                    r["kickoff_utc"], r["kickoff_utc"],
                ))

        execute_values(
            cur,
            f"""
            INSERT INTO {sc}.bets (
                game_id, strategy, horizon, side, sportsbook, line, american_odds,
                mean_market_line, predicted_deviation, pred_wind_mph, pred_rain_in,
                pred_snow_in, pred_temp_f, stake, status, pnl, is_historical_cv,
                created_at, settled_at
            ) VALUES %s
            ON CONFLICT (game_id, strategy) DO NOTHING
            """,
            hist_bets_to_insert,
            page_size=1000,
        )

    evaluate_and_update_bets_and_models(conn_string=conn_string)

    with db_session(conn_string) as (_, cur):
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {sc}.games")
        g_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {sc}.odds_snapshots")
        o_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {sc}.weather_snapshots")
        w_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {sc}.bets")
        b_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt, COALESCE(SUM(pnl), 0) AS pnl FROM {sc}.bets WHERE strategy = '4d_under_0.5'")
        b_4d = cur.fetchone()
        cur.execute(f"SELECT COUNT(*) AS cnt, COALESCE(SUM(pnl), 0) AS pnl FROM {sc}.bets WHERE strategy = '2d_both_0.5'")
        b_2d = cur.fetchone()

    print(
        f"[seed] Complete! Games={g_cnt}, OddsSnapshots={o_cnt}, WeatherSnapshots={w_cnt}, TotalBets={b_cnt}\n"
        f"       4d_under_0.5: {b_4d['cnt']} bets, PnL=${float(b_4d['pnl']):+,.2f}\n"
        f"       2d_both_0.5:  {b_2d['cnt']} bets, PnL=${float(b_2d['pnl']):+,.2f}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed PostgreSQL nfl_weather schema from CSVs.")
    parser.add_argument("--games-csv", required=True)
    parser.add_argument("--snaps-csv", required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    seed_database(args.games_csv, args.snaps_csv, force=args.force)
