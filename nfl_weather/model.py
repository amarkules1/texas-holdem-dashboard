"""
OLS weather-deviation modeling, live bet generation, bet grading,
actual bet performance tracking, and Risk of Ruin (RoR) analytics.
Backed by PostgreSQL (`nfl_weather` schema).

Strategies implemented (strictly outdoor NFL games, Michigan sportsbooks):
  1. `4d_under_0.5`: 4 days out (-96h), Bet Under when predicted deviation <= -0.5 pts
                     on the MI sportsbook with the highest O/U line (tiebreak: highest Under odds).
  2. `2d_both_0.5`:  2 days out (-48h), Bet Under when predicted deviation <= -0.5 pts
                     or Bet Over when predicted deviation >= +0.5 pts on the most favorable MI book.

Model specification (time-matched forecasted weather, NO Temp^2):
  Actual Total - Mean MI Market O/U_h ~ 1 + Pred_Wind_h + Pred_Rain_h + Pred_Snow_h + Pred_Temp_h
"""
from collections import defaultdict
import datetime
import json
import time

import numpy as np
import pandas as pd
from scipy import stats as sp_stats

from nfl_weather.db import db_session, get_db_schema
from nfl_weather.venues import MI_SPORTSBOOKS, sportsbook_display_name

FEATURE_NAMES = ["intercept", "pred_wind_mph", "pred_rain_in", "pred_snow_in", "pred_temp_f"]
FEATURE_LABELS = {
    "intercept": "Intercept",
    "pred_wind_mph": "Forecast Wind (mph)",
    "pred_rain_in": "Forecast Rain (in/hr)",
    "pred_snow_in": "Forecast Snow (in/hr)",
    "pred_temp_f": "Forecast Temp (°F)",
}

THRESHOLD = 0.5
DEFAULT_STAKE = 100.0
STANDARD_BANKROLLS = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 7500, 10000, 15000]

# Simple in-memory cache keyed by DB state watermark so /api/nfl-weather/stats stays instant
_STATS_CACHE = {}


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def american_win_profit(american_odds: float, stake: float = DEFAULT_STAKE) -> float:
    o = float(american_odds)
    if o < 0:
        return stake * (100.0 / abs(o))
    return stake * (o / 100.0)


def grade_bet(side: str, line: float, american_odds: float, total_score: float, stake: float = DEFAULT_STAKE) -> tuple[str, float]:
    if side == "Over":
        if total_score > line:
            return "won", round(american_win_profit(american_odds, stake), 2)
        if total_score < line:
            return "lost", round(-stake, 2)
        return "push", 0.0
    else:  # Under
        if total_score < line:
            return "won", round(american_win_profit(american_odds, stake), 2)
        if total_score > line:
            return "lost", round(-stake, 2)
        return "push", 0.0


def select_best_book(odds_rows: list[dict], side: str) -> dict | None:
    """
    Pick the most favorable Michigan sportsbook:
      - Over:  lowest total_line, tiebreak highest over_odds
      - Under: highest total_line, tiebreak highest under_odds
    """
    if side == "Over":
        cands = [r for r in odds_rows if r.get("total_line") is not None and r.get("over_odds") not in (None, 0)]
        if not cands:
            return None
        cands.sort(key=lambda r: (float(r["total_line"]), -float(r["over_odds"])))
        best = cands[0]
        return {
            "sportsbook": best["sportsbook"],
            "line": float(best["total_line"]),
            "american_odds": float(best["over_odds"]),
        }
    else:
        cands = [r for r in odds_rows if r.get("total_line") is not None and r.get("under_odds") not in (None, 0)]
        if not cands:
            return None
        cands.sort(key=lambda r: (-float(r["total_line"]), -float(r["under_odds"])))
        best = cands[0]
        return {
            "sportsbook": best["sportsbook"],
            "line": float(best["total_line"]),
            "american_odds": float(best["under_odds"]),
        }


def _fit_ols_arrays(X: np.ndarray, y: np.ndarray) -> dict:
    n, k = X.shape
    df_model = k - 1
    df_resid = n - k
    beta, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
    y_hat = X @ beta
    resid = y - y_hat
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1) / df_resid if df_resid > 0 else 0.0
    mse = ss_res / df_resid if df_resid > 0 else np.nan
    rmse = float(np.sqrt(mse)) if np.isfinite(mse) else np.nan

    f_stat = ((ss_tot - ss_res) / df_model) / mse if (df_model > 0 and mse and mse > 0) else 0.0
    f_pval = float(sp_stats.f.sf(f_stat, df_model, df_resid)) if (df_resid > 0 and f_stat > 0) else 1.0

    cov = mse * np.linalg.pinv(X.T @ X)
    se = np.sqrt(np.maximum(np.diag(cov), 1e-18))
    t_vals = beta / se
    p_vals = 2.0 * sp_stats.t.sf(np.abs(t_vals), df_resid)

    coefs = []
    for idx, fname in enumerate(FEATURE_NAMES):
        coefs.append({
            "feature": fname,
            "label": FEATURE_LABELS[fname],
            "coef": round(float(beta[idx]), 6),
            "std_err": round(float(se[idx]), 6),
            "t_stat": round(float(t_vals[idx]), 4),
            "p_value": float(p_vals[idx]),
        })

    return {
        "n_games": int(n),
        "r2": round(float(r2), 6),
        "adj_r2": round(float(adj_r2), 6),
        "rmse": round(float(rmse), 4) if np.isfinite(rmse) else None,
        "f_stat": round(float(f_stat), 4),
        "f_pval": float(f_pval),
        "beta": [float(b) for b in beta],
        "coefficients": coefs,
    }


def fit_ols_model_from_db(cur, horizon: str, schema: str | None = None) -> dict | None:
    """
    Fits the multivariate OLS model for a given horizon ('4d' or '2d')
    on all completed outdoor NFL games stored in PostgreSQL.
    """
    sc = schema or get_db_schema()
    cur.execute(
        f"""
        SELECT
            g.game_id,
            g.season,
            g.total_score,
            o.mean_line,
            w.mean_wind_mph,
            w.mean_rain_in,
            w.mean_snow_in,
            w.mean_temp_f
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
        """,
        (horizon, horizon),
    )
    rows = cur.fetchall()

    if len(rows) < 25:
        return None

    X = np.array(
        [[1.0, r["mean_wind_mph"], r["mean_rain_in"], r["mean_snow_in"], r["mean_temp_f"]] for r in rows],
        dtype=np.float64,
    )
    y = np.array([float(r["total_score"]) - float(r["mean_line"]) for r in rows], dtype=np.float64)

    res = _fit_ols_arrays(X, y)
    res["horizon"] = horizon
    res["seasons_covered"] = sorted({int(r["season"]) for r in rows})
    return res


def predict_deviation(model_info: dict, wind: float, rain: float, snow: float, temp: float) -> float:
    b = model_info["beta"]
    return float(b[0] + b[1] * wind + b[2] * rain + b[3] * snow + b[4] * temp)


def evaluate_and_update_bets_and_models(conn_string: str | None = None) -> dict:
    """
    1. Refits 4d & 2d OLS models on all completed outdoor games in PostgreSQL and saves model_runs.
    2. Settles any pending bets whose games now have final scores.
    3. Evaluates upcoming outdoor games with locked 4d or 2d snapshots and creates new bets
       when predicted deviation crosses the ±0.5 threshold.
    """
    sc = get_db_schema()
    now_iso = utc_now_iso()
    now_ts = int(time.time())
    new_bets = []
    bets_settled = 0

    with db_session(conn_string) as (_, cur):
        models = {}
        for h in ("4d", "2d"):
            m = fit_ols_model_from_db(cur, h, schema=sc)
            if m:
                models[h] = m
                cur.execute(
                    f"SELECT n_games, r2 FROM {sc}.model_runs WHERE horizon = %s ORDER BY id DESC LIMIT 1",
                    (h,),
                )
                prev = cur.fetchone()
                if prev is None or prev["n_games"] != m["n_games"] or abs(float(prev["r2"]) - float(m["r2"])) > 1e-9:
                    cur.execute(
                        f"""
                        INSERT INTO {sc}.model_runs (ran_at, horizon, n_games, r2, adj_r2, f_stat, f_pval, coefficients_json)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            now_iso, h, m["n_games"], m["r2"], m["adj_r2"],
                            m["f_stat"], m["f_pval"], json.dumps(m["coefficients"]),
                        ),
                    )

        # 1. Settle pending bets for finished games
        cur.execute(
            f"""
            SELECT b.id, b.side, b.line, b.american_odds, b.stake, g.total_score
            FROM {sc}.bets b
            JOIN {sc}.games g ON g.game_id = b.game_id
            WHERE b.status = 'pending'
              AND g.status = 'final'
              AND g.total_score IS NOT NULL
            """
        )
        pending_rows = cur.fetchall()

        for pr in pending_rows:
            st, pnl = grade_bet(
                pr["side"], float(pr["line"]), float(pr["american_odds"]),
                float(pr["total_score"]), float(pr["stake"]),
            )
            cur.execute(
                f"UPDATE {sc}.bets SET status = %s, pnl = %s, settled_at = %s WHERE id = %s",
                (st, pnl, now_iso, pr["id"]),
            )
            bets_settled += 1

        # 2. Evaluate upcoming outdoor games for 4d_under_0.5 and 2d_both_0.5
        cur.execute(
            f"""
            SELECT game_id, away_team, home_team, kickoff_utc, kickoff_ts, venue_name
            FROM {sc}.games
            WHERE indoor_outdoor = 'Outdoors'
              AND status != 'final'
              AND kickoff_ts > %s
            """,
            (now_ts,),
        )
        upcoming = cur.fetchall()

        # Single-shot evaluation specs matching exact 96h (-4d) and 48h (-2d) backtest marks
        strategy_specs = [
            ("4d_under_0.5", "4d", True, False, 94.0, 96.5),   # Unders ONLY, single check at 96h mark
            ("2d_both_0.5", "2d", True, True, 46.0, 48.5),     # Both Unders & Overs, single check at 48h mark
        ]

        for ug in upcoming:
            gid = ug["game_id"]
            hours_to_ko = round((ug["kickoff_ts"] - now_ts) / 3600.0, 2)
            for strat_name, horizon, allow_under, allow_over, min_hours, max_hours in strategy_specs:
                if horizon not in models:
                    continue
                if not (min_hours <= hours_to_ko <= max_hours):
                    continue

                # Strictly single-shot: skip if already evaluated (bet OR no_bet) or bet already exists
                cur.execute(
                    f"SELECT 1 FROM {sc}.strategy_evaluations WHERE game_id = %s AND strategy = %s",
                    (gid, strat_name),
                )
                if cur.fetchone():
                    continue

                cur.execute(
                    f"SELECT id FROM {sc}.bets WHERE game_id = %s AND strategy = %s",
                    (gid, strat_name),
                )
                if cur.fetchone():
                    continue

                cur.execute(
                    f"""
                    SELECT mean_wind_mph, mean_rain_in, mean_snow_in, mean_temp_f
                    FROM {sc}.weather_snapshots
                    WHERE game_id = %s AND horizon = %s
                    """,
                    (gid, horizon),
                )
                w = cur.fetchone()
                if not w or any(w[k] is None for k in ("mean_wind_mph", "mean_rain_in", "mean_snow_in", "mean_temp_f")):
                    continue

                cur.execute(
                    f"""
                    SELECT sportsbook, total_line, over_odds, under_odds
                    FROM {sc}.odds_snapshots
                    WHERE game_id = %s AND horizon = %s
                    """,
                    (gid, horizon),
                )
                o_rows = [dict(r) for r in cur.fetchall()]
                if not o_rows:
                    continue

                pred_dev = predict_deviation(
                    models[horizon],
                    float(w["mean_wind_mph"]),
                    float(w["mean_rain_in"]),
                    float(w["mean_snow_in"]),
                    float(w["mean_temp_f"]),
                )

                side = None
                if allow_under and pred_dev <= -THRESHOLD:
                    side = "Under"
                elif allow_over and pred_dev >= THRESHOLD:
                    side = "Over"

                best = select_best_book(o_rows, side) if side else None
                decision = "bet" if (side and best) else "no_bet"

                # Permanently lock this single-shot evaluation so subsequent hourly scrapes never re-test it
                cur.execute(
                    f"""
                    INSERT INTO {sc}.strategy_evaluations (
                        game_id, strategy, horizon, evaluated_at, hours_to_kickoff,
                        predicted_deviation, decision
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (game_id, strategy) DO NOTHING
                    """,
                    (gid, strat_name, horizon, now_iso, hours_to_ko, round(pred_dev, 4), decision),
                )

                if decision != "bet":
                    continue

                mean_mkt = float(np.mean([float(r["total_line"]) for r in o_rows]))
                cur.execute(
                    f"""
                    INSERT INTO {sc}.bets (
                        game_id, strategy, horizon, side, sportsbook, line, american_odds,
                        mean_market_line, predicted_deviation, pred_wind_mph, pred_rain_in,
                        pred_snow_in, pred_temp_f, stake, status, pnl, is_historical_cv, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', NULL, 0, %s)
                    ON CONFLICT (game_id, strategy) DO NOTHING
                    """,
                    (
                        gid, strat_name, horizon, side, best["sportsbook"],
                        best["line"], best["american_odds"], round(mean_mkt, 2),
                        round(pred_dev, 4),
                        round(float(w["mean_wind_mph"]), 2),
                        round(float(w["mean_rain_in"]), 4),
                        round(float(w["mean_snow_in"]), 4),
                        round(float(w["mean_temp_f"]), 2),
                        DEFAULT_STAKE, now_iso,
                    ),
                )
                new_bets.append({
                    "game_id": gid,
                    "matchup": f"{ug['away_team']} @ {ug['home_team']}",
                    "venue_name": ug["venue_name"],
                    "kickoff_utc": ug["kickoff_utc"],
                    "strategy": strat_name,
                    "side": side,
                    "sportsbook": sportsbook_display_name(best["sportsbook"]),
                    "line": best["line"],
                    "american_odds": best["american_odds"],
                    "predicted_deviation": round(pred_dev, 3),
                    "pred_wind_mph": round(float(w["mean_wind_mph"]), 2),
                    "pred_rain_in": round(float(w["mean_rain_in"]), 4),
                    "pred_snow_in": round(float(w["mean_snow_in"]), 4),
                    "pred_temp_f": round(float(w["mean_temp_f"]), 2),
                    "stake": DEFAULT_STAKE,
                })

    _STATS_CACHE.clear()
    return {
        "new_bets_created": len(new_bets),
        "bets_settled": bets_settled,
        "new_bets": new_bets,
    }


def compute_upcoming_watchlist(cur, models: dict, schema: str | None = None) -> list[dict]:
    """
    Shows all upcoming outdoor NFL games over the next 14 days with their latest
    scraped MI sportsbook totals, Open-Meteo weather forecast, live projected 4d/2d
    deviations, and whether a bet is already locked or approaching a trigger window.
    Uses batched PostgreSQL queries to avoid N+1 round trips.
    """
    sc = schema or get_db_schema()
    now_ts = int(time.time())
    cur.execute(
        f"""
        SELECT game_id, season, week, game_date, kickoff_utc, kickoff_ts,
               away_team, home_team, venue_name, venue_lat, venue_lon, roof_type, status
        FROM {sc}.games
        WHERE indoor_outdoor = 'Outdoors'
          AND status != 'final'
          AND kickoff_ts > %s
        ORDER BY kickoff_ts ASC
        LIMIT 40
        """,
        (now_ts - 3600,),
    )
    games = cur.fetchall()
    if not games:
        return []

    gids = [int(g["game_id"]) for g in games]

    # Batch-fetch weather, odds, bets, and strategy evaluations for all upcoming games
    weather_by_game = defaultdict(dict)
    cur.execute(
        f"""
        SELECT * FROM {sc}.weather_snapshots
        WHERE game_id = ANY(%s) AND horizon IN ('latest', '2d', '4d')
        """,
        (gids,),
    )
    for r in cur.fetchall():
        weather_by_game[int(r["game_id"])][r["horizon"]] = dict(r)

    odds_by_game = defaultdict(lambda: defaultdict(list))
    cur.execute(
        f"""
        SELECT game_id, horizon, sportsbook, total_line, over_odds, under_odds, captured_at
        FROM {sc}.odds_snapshots
        WHERE game_id = ANY(%s) AND horizon IN ('latest', '2d', '4d')
        """,
        (gids,),
    )
    for r in cur.fetchall():
        odds_by_game[int(r["game_id"])][r["horizon"]].append(dict(r))

    bets_by_game = defaultdict(list)
    cur.execute(
        f"""
        SELECT game_id, strategy, side, sportsbook, line, american_odds, predicted_deviation
        FROM {sc}.bets
        WHERE game_id = ANY(%s)
        """,
        (gids,),
    )
    for r in cur.fetchall():
        bets_by_game[int(r["game_id"])].append(dict(r))

    evals_by_game = defaultdict(dict)
    cur.execute(
        f"""
        SELECT game_id, strategy, decision, hours_to_kickoff, predicted_deviation
        FROM {sc}.strategy_evaluations
        WHERE game_id = ANY(%s)
        """,
        (gids,),
    )
    for r in cur.fetchall():
        evals_by_game[int(r["game_id"])][r["strategy"]] = dict(r)

    out = []
    for g in games:
        gid = int(g["game_id"])
        hours_to_ko = round((g["kickoff_ts"] - now_ts) / 3600.0, 1)

        # Prefer latest weather, fallback to 2d or 4d
        w_map = weather_by_game.get(gid, {})
        w = w_map.get("latest") or w_map.get("2d") or w_map.get("4d")

        o_map = odds_by_game.get(gid, {})
        o_rows = o_map.get("latest") or o_map.get("2d") or o_map.get("4d") or []

        existing_bets = bets_by_game.get(gid, [])

        pred_4d = None
        pred_2d = None
        if w and all(w[k] is not None for k in ("mean_wind_mph", "mean_rain_in", "mean_snow_in", "mean_temp_f")):
            if "4d" in models:
                pred_4d = round(
                    predict_deviation(models["4d"], w["mean_wind_mph"], w["mean_rain_in"], w["mean_snow_in"], w["mean_temp_f"]),
                    3,
                )
            if "2d" in models:
                pred_2d = round(
                    predict_deviation(models["2d"], w["mean_wind_mph"], w["mean_rain_in"], w["mean_snow_in"], w["mean_temp_f"]),
                    3,
                )

        evals_map = evals_by_game.get(gid, {})
        bets_by_strat = {b["strategy"]: b for b in existing_bets}

        # Best MI Under/Over should reflect the snapshot at the time of the most recent signal
        # (preferring the most recent bet trigger, then most recent evaluation, else latest live odds).
        signal_horizon = None
        if "2d_both_0.5" in bets_by_strat:
            signal_horizon = "2d"
        elif "4d_under_0.5" in bets_by_strat:
            signal_horizon = "4d"
        elif "2d_both_0.5" in evals_map:
            signal_horizon = "2d"
        elif "4d_under_0.5" in evals_map:
            signal_horizon = "4d"

        if signal_horizon and o_map.get(signal_horizon):
            best_odds_rows = o_map[signal_horizon]
            best_odds_source = signal_horizon
        else:
            best_odds_rows = o_rows
            best_odds_source = "latest" if o_map.get("latest") else ("2d" if o_map.get("2d") else ("4d" if o_map.get("4d") else None))

        best_under = select_best_book(best_odds_rows, "Under") if best_odds_rows else None
        best_over = select_best_book(best_odds_rows, "Over") if best_odds_rows else None

        # Ensure a locked bet's exact recorded line/book is preserved even if its snapshot is missing
        active_bet = bets_by_strat.get("2d_both_0.5") or bets_by_strat.get("4d_under_0.5")
        if active_bet and not (signal_horizon and o_map.get(signal_horizon)):
            bet_pick = {
                "sportsbook": active_bet["sportsbook"],
                "line": float(active_bet["line"]),
                "american_odds": float(active_bet["american_odds"]),
            }
            if active_bet["side"] == "Under":
                best_under = bet_pick
            elif active_bet["side"] == "Over":
                best_over = bet_pick
            best_odds_source = "2d" if active_bet["strategy"] == "2d_both_0.5" else "4d"

        best_odds_captured_at = (
            max((r.get("captured_at") for r in best_odds_rows if r.get("captured_at")), default=None)
            if best_odds_rows else None
        )
        mean_line = round(float(np.mean([float(r["total_line"]) for r in o_rows])), 2) if o_rows else None

        def _horizon_status(strat_key, label_prefix, target_h, win_lo, win_hi):
            if strat_key in bets_by_strat:
                side = bets_by_strat[strat_key]["side"].upper()
                return {"text": f"{label_prefix}: {side} BET", "state": "bet"}
            ev = evals_map.get(strat_key)
            if ev and ev["decision"] == "no_bet":
                return {"text": f"{label_prefix}: No Bet", "state": "no_bet"}
            if hours_to_ko > win_hi:
                hrs = max(1, int(round(hours_to_ko - target_h)))
                return {"text": f"{label_prefix}: In {hrs}h", "state": "upcoming"}
            if win_lo <= hours_to_ko <= win_hi:
                return {"text": f"{label_prefix}: Due Now", "state": "due"}
            return {"text": f"{label_prefix}: Missed/Past", "state": "past"}

        status_4d = _horizon_status("4d_under_0.5", "4d", 96.0, 94.0, 96.5)
        status_2d = _horizon_status("2d_both_0.5", "2d", 48.0, 46.0, 48.5)

        out.append({
            "game_id": gid,
            "season": g["season"],
            "week": g["week"],
            "game_date": g["game_date"],
            "kickoff_utc": g["kickoff_utc"],
            "hours_to_kickoff": hours_to_ko,
            "away_team": g["away_team"],
            "home_team": g["home_team"],
            "venue_name": g["venue_name"],
            "venue_lat": g["venue_lat"],
            "venue_lon": g["venue_lon"],
            "mean_line": mean_line,
            "num_books": len(o_rows),
            "best_under": (
                {**best_under, "sportsbook_name": sportsbook_display_name(best_under["sportsbook"])}
                if best_under else None
            ),
            "best_over": (
                {**best_over, "sportsbook_name": sportsbook_display_name(best_over["sportsbook"])}
                if best_over else None
            ),
            "best_odds_source": best_odds_source,
            "best_odds_captured_at": best_odds_captured_at,
            "pred_wind_mph": round(float(w["mean_wind_mph"]), 1) if w and w["mean_wind_mph"] is not None else None,
            "pred_rain_in": round(float(w["mean_rain_in"]), 3) if w and w["mean_rain_in"] is not None else None,
            "pred_snow_in": round(float(w["mean_snow_in"]), 3) if w and w["mean_snow_in"] is not None else None,
            "pred_temp_f": round(float(w["mean_temp_f"]), 1) if w and w["mean_temp_f"] is not None else None,
            "pred_dev_4d": pred_4d,
            "pred_dev_2d": pred_2d,
            "in_4d_window": 94.0 <= hours_to_ko <= 96.5,
            "in_2d_window": 46.0 <= hours_to_ko <= 48.5,
            "locked_bets": existing_bets,
            "status_4d": status_4d,
            "status_2d": status_2d,
        })

    return out


def _bet_week_key(row: dict) -> str:
    wk = row.get("week")
    if wk is not None and not pd.isna(wk):
        return f"{row['season']}_W{int(wk):02d}"
    gd = str(row.get("game_date") or "")[:10]
    try:
        iso = datetime.date.fromisoformat(gd).isocalendar()
        return f"{iso.year}_ISO{iso.week:02d}"
    except Exception:
        return f"{row['season']}_{gd[:7]}"


def _summarize_bet_group(rows: list[dict]) -> dict:
    settled = [r for r in rows if r["status"] in ("won", "lost", "push")]
    pending = [r for r in rows if r["status"] == "pending"]
    wins = sum(1 for r in settled if r["status"] == "won")
    losses = sum(1 for r in settled if r["status"] == "lost")
    pushes = sum(1 for r in settled if r["status"] == "push")
    n_decided = wins + losses
    n_settled = len(settled)
    total_stake = sum(float(r["stake"]) for r in settled)
    total_pnl = sum(float(r["pnl"] or 0.0) for r in settled)
    win_pct = round(100.0 * wins / n_decided, 2) if n_decided > 0 else 0.0
    roi_pct = round(100.0 * total_pnl / total_stake, 2) if total_stake > 0 else 0.0
    avg_odds = (
        round(float(np.mean([float(r["american_odds"]) for r in settled])), 1)
        if settled else None
    )

    wk_counts = defaultdict(int)
    for r in settled:
        wk_counts[_bet_week_key(r)] += 1
    avg_wk = round(float(np.mean(list(wk_counts.values()))), 2) if wk_counts else 0.0
    max_wk = max(wk_counts.values()) if wk_counts else 0

    return {
        "bets": n_settled,
        "pending": len(pending),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "win_pct": win_pct,
        "total_stake": round(total_stake, 2),
        "pnl": round(total_pnl, 2),
        "roi_pct": roi_pct,
        "avg_odds": avg_odds,
        "avg_bets_per_week": avg_wk,
        "max_bets_per_week": max_wk,
    }


def _compute_risk_of_ruin(settled_bets: list[dict], custom_bankroll: float = 5000.0, unit_stake: float = 100.0) -> dict:
    """
    Computes empirical Risk of Ruin (RoR) using weekly-block bootstrap Monte Carlo
    (20,000 simulated 5-season = 100-active-week paths) plus closed-form infinite-horizon
    diffusion approximation and a conservative 50%-edge haircut stress test.
    """
    if not settled_bets:
        return {"profiles": [], "table": [], "bankrolls": STANDARD_BANKROLLS, "unit_stake": unit_stake}

    scale = float(unit_stake) / DEFAULT_STAKE
    bankroll_grid = sorted(set(STANDARD_BANKROLLS + [int(round(custom_bankroll))]))

    df = pd.DataFrame(settled_bets)
    df["pnl_scaled"] = df["pnl"].astype(float) * scale
    df["stake_scaled"] = df["stake"].astype(float) * scale
    df["week_key"] = [_bet_week_key(r) for r in settled_bets]

    subsets = [
        ("4d_under_0.5", "4d 0.5 Unders Only", df[df["strategy"] == "4d_under_0.5"]),
        ("2d_both_0.5", "2d 0.5 Both (O+U)", df[df["strategy"] == "2d_both_0.5"]),
        ("combined", "Combined (4d U + 2d Both)", df),
    ]

    rng = np.random.default_rng(2026)
    n_sims = 20_000
    n_weeks = 100  # ~5 full NFL seasons (~20 active betting weeks per season)

    profiles = []
    table_rows = []

    for key, label, sub in subsets:
        if len(sub) < 10:
            continue
        wk = sub.groupby("week_key", sort=False).agg(
            pnl=("pnl_scaled", "sum"),
            stake=("stake_scaled", "sum"),
            bets=("id", "count"),
        )
        chron = sub.sort_values("kickoff_ts")
        game_grp = chron.groupby("game_id", sort=False).agg(
            pnl=("pnl_scaled", "sum"),
            stake=("stake_scaled", "sum"),
            kickoff_ts=("kickoff_ts", "min"),
        ).sort_values("kickoff_ts")

        cum_eq = game_grp["pnl"].cumsum()
        running_peak = np.maximum(0.0, cum_eq.cummax())
        hist_max_dd = float((cum_eq - running_peak).min())

        gpnl = game_grp["pnl"].to_numpy(dtype=np.float64)
        mu_g = float(np.mean(gpnl))
        var_g = float(np.var(gpnl, ddof=1)) if len(gpnl) > 1 else 1.0
        sd_g = float(np.sqrt(var_g))

        wk_pnls = wk["pnl"].to_numpy(dtype=np.float64)
        wk_stakes = wk["stake"].to_numpy(dtype=np.float64)
        mean_wk = float(np.mean(wk_pnls))

        idx_sim = rng.integers(0, len(wk_pnls), size=(n_sims, n_weeks))
        sim_pnls = wk_pnls[idx_sim]
        sim_stakes = wk_stakes[idx_sim]
        sim_pnls_half = sim_pnls - 0.5 * mean_wk

        cum_after = np.cumsum(sim_pnls, axis=1)
        cum_before = np.hstack([np.zeros((n_sims, 1)), cum_after[:, :-1]])
        min_post = cum_after.min(axis=1)
        min_margin = (cum_before - sim_stakes).min(axis=1)

        cum_after_half = np.cumsum(sim_pnls_half, axis=1)
        min_post_half = cum_after_half.min(axis=1)

        profiles.append({
            "key": key,
            "label": label,
            "unique_games": int(len(game_grp)),
            "total_bets": int(len(sub)),
            "mean_pnl_per_game": round(mu_g, 2),
            "sd_pnl_per_game": round(sd_g, 2),
            "max_weekly_stake": round(float(wk["stake"].max()), 2),
            "worst_week_pnl": round(float(wk["pnl"].min()), 2),
            "hist_max_drawdown": round(hist_max_dd, 2),
        })

        for B in bankroll_grid:
            b_val = float(B)
            ror_hard_5yr = float((b_val + min_post <= 0).mean() * 100.0)
            ror_margin_5yr = float(((b_val + min_post <= 0) | (b_val + min_margin < 0)).mean() * 100.0)
            ror_inf = float(np.exp(-2.0 * mu_g * b_val / var_g) * 100.0) if (mu_g > 0 and var_g > 0) else 100.0
            ror_half_5yr = float((b_val + min_post_half <= 0).mean() * 100.0)
            ror_half_inf = float(np.exp(-2.0 * (0.5 * mu_g) * b_val / var_g) * 100.0) if (mu_g > 0 and var_g > 0) else 100.0

            table_rows.append({
                "strategy_key": key,
                "strategy_label": label,
                "bankroll": int(B),
                "units": round(b_val / float(unit_stake), 1),
                "ror_hard_5yr": round(ror_hard_5yr, 2),
                "ror_margin_5yr": round(ror_margin_5yr, 2),
                "ror_infinite": round(min(ror_inf, 100.0), 2),
                "ror_half_edge_5yr": round(ror_half_5yr, 2),
                "ror_half_edge_inf": round(min(ror_half_inf, 100.0), 2),
            })

    return {
        "unit_stake": float(unit_stake),
        "custom_bankroll": int(round(custom_bankroll)),
        "bankrolls": bankroll_grid,
        "profiles": profiles,
        "table": table_rows,
    }


def compute_full_stats(
    conn_string: str | None = None,
    custom_bankroll: float = 5000.0,
    unit_stake: float = 100.0,
) -> dict:
    """
    Computes live refitted OLS models, actual bet performance (overall, live-only,
    by strategy, by season, cumulative equity curve), Risk of Ruin, and upcoming
    outdoor game watchlist directly from PostgreSQL.
    """
    sc = get_db_schema()
    with db_session(conn_string) as (_, cur):
        cur.execute(
            f"""
            SELECT
                (SELECT COUNT(*) FROM {sc}.bets) AS n_bets,
                (SELECT MAX(COALESCE(settled_at, created_at)) FROM {sc}.bets) AS last_bet_ts,
                (SELECT COUNT(*) FROM {sc}.games WHERE status = 'final') AS n_final_games,
                (SELECT MAX(finished_at) FROM {sc}.scrape_runs) AS last_scrape_ts
            """
        )
        wm = cur.fetchone()
        cache_key = (
            wm["n_bets"], wm["last_bet_ts"], wm["n_final_games"], wm["last_scrape_ts"],
            round(float(custom_bankroll), 2), round(float(unit_stake), 2),
        )
        if cache_key in _STATS_CACHE:
            return _STATS_CACHE[cache_key]

        # 1. Live refitted OLS models on all completed outdoor games
        models = {}
        for h in ("4d", "2d"):
            m = fit_ols_model_from_db(cur, h, schema=sc)
            if m:
                models[h] = m

        # 2. Fetch all bets joined with game info
        cur.execute(
            f"""
            SELECT b.*, g.season, g.week, g.game_date, g.kickoff_utc, g.kickoff_ts,
                   g.away_team, g.home_team, g.away_score, g.home_score, g.total_score,
                   g.venue_name, g.status AS game_status
            FROM {sc}.bets b
            JOIN {sc}.games g ON g.game_id = b.game_id
            ORDER BY g.kickoff_ts ASC, b.id ASC
            """
        )
        bet_rows = [dict(r) for r in cur.fetchall()]

        settled_all = [r for r in bet_rows if r["status"] in ("won", "lost", "push")]
        live_bets = [r for r in bet_rows if r["is_historical_cv"] == 0]
        hist_bets = [r for r in bet_rows if r["is_historical_cv"] == 1]

        perf = {
            "combined": _summarize_bet_group(bet_rows),
            "live_only": _summarize_bet_group(live_bets),
            "historical_cv": _summarize_bet_group(hist_bets),
            "by_strategy": {
                "4d_under_0.5": _summarize_bet_group([r for r in bet_rows if r["strategy"] == "4d_under_0.5"]),
                "2d_both_0.5": _summarize_bet_group([r for r in bet_rows if r["strategy"] == "2d_both_0.5"]),
            },
            "by_side": {
                "Under": _summarize_bet_group([r for r in bet_rows if r["side"] == "Under"]),
                "Over": _summarize_bet_group([r for r in bet_rows if r["side"] == "Over"]),
            },
            "by_sportsbook": {
                slug: {
                    "slug": slug,
                    "name": disp,
                    **_summarize_bet_group([r for r in bet_rows if r["sportsbook"] == slug]),
                }
                for slug, disp in MI_SPORTSBOOKS.items()
            },
        }

        seasons = sorted({int(r["season"]) for r in settled_all})
        by_season = []
        for yr in seasons:
            yr_all = [r for r in settled_all if int(r["season"]) == yr]
            yr_4d = [r for r in yr_all if r["strategy"] == "4d_under_0.5"]
            yr_2d = [r for r in yr_all if r["strategy"] == "2d_both_0.5"]
            by_season.append({
                "season": yr,
                "combined": _summarize_bet_group(yr_all),
                "4d_under_0.5": _summarize_bet_group(yr_4d),
                "2d_both_0.5": _summarize_bet_group(yr_2d),
            })
        perf["by_season"] = by_season

        eq_by_date = defaultdict(lambda: {"4d": 0.0, "2d": 0.0, "combined": 0.0, "bets": 0})
        for r in settled_all:
            d = r["game_date"]
            p = float(r["pnl"] or 0.0)
            eq_by_date[d]["combined"] += p
            eq_by_date[d]["bets"] += 1
            if r["strategy"] == "4d_under_0.5":
                eq_by_date[d]["4d"] += p
            else:
                eq_by_date[d]["2d"] += p

        cum_4d = cum_2d = cum_comb = 0.0
        equity_curve = []
        for d in sorted(eq_by_date.keys()):
            cum_4d += eq_by_date[d]["4d"]
            cum_2d += eq_by_date[d]["2d"]
            cum_comb += eq_by_date[d]["combined"]
            equity_curve.append({
                "date": d,
                "cum_4d": round(cum_4d, 2),
                "cum_2d": round(cum_2d, 2),
                "cum_combined": round(cum_comb, 2),
                "day_bets": eq_by_date[d]["bets"],
            })
        perf["equity_curve"] = equity_curve

        # 3. Risk of Ruin
        ror = _compute_risk_of_ruin(settled_all, custom_bankroll=custom_bankroll, unit_stake=unit_stake)

        # 4. Upcoming outdoor watchlist
        watchlist = compute_upcoming_watchlist(cur, models, schema=sc)

        # 5. DB overview counts
        cur.execute(
            f"""
            SELECT
                (SELECT COUNT(*) FROM {sc}.games) AS total_games,
                (SELECT COUNT(*) FROM {sc}.games WHERE indoor_outdoor = 'Outdoors' AND status = 'final') AS completed_outdoor_games,
                (SELECT COUNT(*) FROM {sc}.odds_snapshots) AS total_odds_snapshots,
                (SELECT COUNT(*) FROM {sc}.weather_snapshots) AS total_weather_snapshots
            """
        )
        counts = cur.fetchone()
        cur.execute(f"SELECT * FROM {sc}.scrape_runs ORDER BY id DESC LIMIT 1")
        last_scrape = cur.fetchone()

        result = {
            "generated_at": utc_now_iso(),
            "db_summary": dict(counts),
            "last_scrape": dict(last_scrape) if last_scrape else None,
            "models": models,
            "performance": perf,
            "risk_of_ruin": ror,
            "watchlist": watchlist,
        }
        _STATS_CACHE.clear()
        _STATS_CACHE[cache_key] = result
        return result
