"""
Weather-deviation modeling (V2 default + V1 legacy), live bet generation, bet grading,
actual bet performance tracking, and Risk of Ruin (RoR) analytics.
Backed by PostgreSQL (`nfl_weather` schema).

V2 Model & Strategies (default, public, email-alerting):
  - Regular & Postseason outdoor NFL games only (`game_type != 'PRE'`).
  - Target: `Actual Total - Clean Consensus Median MI O/U_h` (filtering scraped alt-line
    outliers > 2.5 pts from raw median when >= 3 books are posted).
  - Specification: `1 + Pred_Wind_h + Pred_Rain_h` with non-positive weather slope bounds
    (`beta_wind <= 0`, `beta_rain <= 0`) via bounded least squares, eliminating noisy/wrong-signed
    snow & temperature extrapolation.
  - Book selection: EV-maximizing across clean MI sportsbooks (`-130 <= odds <= +125`) using
    continuity-corrected Normal win/loss/push probabilities against implied vig.
  - Strategies (strictly single-shot at 96h and 48h marks, Unders only):
      1. `v2_4d_under`: 4 days out (94.0–96.5h), Bet Under when `pred_dev <= -0.5` AND `ev_pct >= +0.5%`.
      2. `v2_2d_under`: 2 days out (46.0–48.5h), Bet Under when `pred_dev <= -0.5` AND `ev_pct >= +0.5%`.

V1 Model & Strategies (legacy, admin-only tab, no email alerts):
  - All outdoor NFL games (including preseason), `Actual Total - Mean MI Market O/U_h ~ 1 + Wind + Rain + Snow + Temp`.
  - Lexicographic book selection `(line, -odds)`.
  - Strategies: `4d_under_0.5` (94.0–96.5h, Unders <= -0.5) and `2d_both_0.5` (46.0–48.5h, Overs/Unders ±0.5).
"""
from collections import defaultdict
import datetime
import json
import time

import numpy as np
import pandas as pd
from scipy import stats as sp_stats
from scipy.optimize import lsq_linear

from nfl_weather.db import db_session, get_db_schema
from nfl_weather.venues import MI_SPORTSBOOKS, sportsbook_display_name

# V1 Legacy Features
V1_FEATURE_NAMES = ["intercept", "pred_wind_mph", "pred_rain_in", "pred_snow_in", "pred_temp_f"]
FEATURE_NAMES = V1_FEATURE_NAMES

# V2 Clean Features (non-positive slopes enforced on wind & rain)
V2_FEATURE_NAMES = ["intercept", "pred_wind_mph", "pred_rain_in"]
V2_UPPER_BOUNDS = [np.inf, 0.0, 0.0]

FEATURE_LABELS = {
    "intercept": "Intercept",
    "pred_wind_mph": "Forecast Wind (mph)",
    "pred_rain_in": "Forecast Rain (in/hr)",
    "pred_snow_in": "Forecast Snow (in/hr)",
    "pred_temp_f": "Forecast Temp (°F)",
}

THRESHOLD = 0.5
V2_WEATHER_THRESHOLD = 0.5
V2_MIN_EV_PCT = 0.5
V2_MAX_LINE_DEV_FROM_MEDIAN = 2.5
V2_MIN_AMERICAN_ODDS = -130.0
V2_MAX_AMERICAN_ODDS = 125.0
V2_DEFAULT_SIGMA = 12.9

DEFAULT_STAKE = 100.0
STANDARD_BANKROLLS = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 7500, 10000, 15000]

V1_STRATEGIES = ("4d_under_0.5", "2d_both_0.5")
V2_STRATEGIES = ("v2_4d_under", "v2_2d_under")

STRATEGY_META = {
    "v2_4d_under": {"label": "4d Under (V2)", "short_label": "4d Unders", "model_version": "v2", "horizon": "4d"},
    "v2_2d_under": {"label": "2d Under (V2)", "short_label": "2d Unders", "model_version": "v2", "horizon": "2d"},
    "4d_under_0.5": {"label": "4d 0.5 Under", "short_label": "4d 0.5 Unders", "model_version": "v1", "horizon": "4d"},
    "2d_both_0.5": {"label": "2d 0.5 O/U", "short_label": "2d 0.5 Both", "model_version": "v1", "horizon": "2d"},
}

# Simple in-memory cache keyed by (DB state watermark, model_version, bankroll, unit)
_STATS_CACHE = {}


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strategy_display_label(strategy: str) -> str:
    meta = STRATEGY_META.get(str(strategy))
    if meta:
        return meta["label"]
    return str(strategy)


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


# ---------------- V1 Legacy Book Selection & OLS ----------------

def select_best_book(odds_rows: list[dict], side: str) -> dict | None:
    """
    V1 Legacy selector: pick the Michigan sportsbook purely by raw line first,
    tiebreaking by American odds.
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


def _fit_ols_arrays(X: np.ndarray, y: np.ndarray, feature_names: list[str] | None = None) -> dict:
    fnames = feature_names or V1_FEATURE_NAMES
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
    for idx, fname in enumerate(fnames):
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
    Fits the V1 legacy 5-parameter multivariate OLS model for a given horizon ('4d' or '2d')
    on all completed outdoor NFL games (including preseason) against AVG(total_line).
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

    res = _fit_ols_arrays(X, y, V1_FEATURE_NAMES)
    res["horizon"] = horizon
    res["model_version"] = "v1"
    res["seasons_covered"] = sorted({int(r["season"]) for r in rows})
    return res


def predict_deviation(model_info: dict, wind: float, rain: float, snow: float = 0.0, temp: float = 60.0) -> float:
    b = model_info["beta"]
    if model_info.get("model_version") == "v2" or len(b) == 3:
        return float(b[0] + b[1] * wind + b[2] * rain)
    return float(b[0] + b[1] * wind + b[2] * rain + b[3] * snow + b[4] * temp)


# ---------------- V2 Clean Consensus, EV Book Selection & Constrained OLS ----------------

def clean_odds_rows_v2(
    odds_rows: list[dict],
    max_line_dev: float = V2_MAX_LINE_DEV_FROM_MEDIAN,
) -> tuple[list[dict], float | None]:
    """
    Filters out scraped alternate totals / 1H totals (> 2.5 pts from raw median when >= 3 books)
    and returns `(cleaned_rows, clean_consensus_median_line)`.
    """
    valid = [r for r in (odds_rows or []) if r.get("total_line") is not None]
    if not valid:
        return [], None
    raw_med = float(np.median([float(r["total_line"]) for r in valid]))
    if len(valid) >= 3:
        cleaned = [r for r in valid if abs(float(r["total_line"]) - raw_med) <= max_line_dev]
        if not cleaned:
            cleaned = valid
    else:
        cleaned = valid
    clean_med = float(np.median([float(r["total_line"]) for r in cleaned]))
    return cleaned, clean_med


def compute_bet_ev_v2(
    side: str,
    line: float,
    american_odds: float,
    mu_hat: float,
    sigma: float = V2_DEFAULT_SIGMA,
) -> dict:
    """
    Computes continuity-corrected Normal win, loss, and push probabilities for integer NFL
    total scores around expected total `mu_hat` (with residual SD `sigma`) and returns EV%.
    """
    sig = max(float(sigma or V2_DEFAULT_SIGMA), 1.0)
    lv = float(line)
    mu = float(mu_hat)
    frac = round(lv % 1.0, 2)
    is_half = abs(frac - 0.5) < 0.05

    if side == "Under":
        if is_half:
            p_win = float(sp_stats.norm.cdf((lv - mu) / sig))
            p_lose = 1.0 - p_win
            p_push = 0.0
        else:
            p_win = float(sp_stats.norm.cdf((lv - 0.5 - mu) / sig))
            p_lose = 1.0 - float(sp_stats.norm.cdf((lv + 0.5 - mu) / sig))
            p_push = max(0.0, 1.0 - p_win - p_lose)
    else:
        if is_half:
            p_lose = float(sp_stats.norm.cdf((lv - mu) / sig))
            p_win = 1.0 - p_lose
            p_push = 0.0
        else:
            p_win = 1.0 - float(sp_stats.norm.cdf((lv + 0.5 - mu) / sig))
            p_lose = float(sp_stats.norm.cdf((lv - 0.5 - mu) / sig))
            p_push = max(0.0, 1.0 - p_win - p_lose)

    win_mult = american_win_profit(float(american_odds), 1.0)
    ev_pct = 100.0 * (p_win * win_mult - p_lose)
    return {
        "ev_pct": round(float(ev_pct), 4),
        "p_win": round(float(p_win), 4),
        "p_lose": round(float(p_lose), 4),
        "p_push": round(float(p_push), 4),
    }


def select_best_book_v2(
    odds_rows: list[dict],
    side: str,
    mu_hat: float,
    sigma: float = V2_DEFAULT_SIGMA,
    min_odds: float = V2_MIN_AMERICAN_ODDS,
    max_odds: float = V2_MAX_AMERICAN_ODDS,
) -> dict | None:
    """
    V2 EV-aware Michigan sportsbook selector:
      1. Rejects scraped alt-line outliers (> 2.5 pts from median when >= 3 books).
      2. Rejects extreme-vig alt lines outside [-130, +125].
      3. Ranks candidate books by continuity-corrected Normal Expected Value (`ev_pct`),
         trading off half-points against vig mathematically rather than raw line first.
    """
    cleaned, _ = clean_odds_rows_v2(odds_rows)
    if not cleaned:
        return None

    odds_field = "under_odds" if side == "Under" else "over_odds"
    best = None
    best_key = None

    for r in cleaned:
        raw_o = r.get(odds_field)
        if raw_o is None:
            continue
        try:
            o_val = float(raw_o)
            l_val = float(r["total_line"])
        except (TypeError, ValueError):
            continue
        if o_val == 0 or o_val < min_odds or o_val > max_odds:
            continue

        ev_info = compute_bet_ev_v2(side, l_val, o_val, mu_hat, sigma)
        line_pref = l_val if side == "Under" else -l_val
        sort_key = (ev_info["ev_pct"], line_pref, o_val)
        if best_key is None or sort_key > best_key:
            best_key = sort_key
            best = {
                "sportsbook": r["sportsbook"],
                "line": l_val,
                "american_odds": o_val,
                "ev_pct": ev_info["ev_pct"],
                "p_win": ev_info["p_win"],
            }

    return best


def fit_v2_constrained_arrays(X: np.ndarray, y: np.ndarray) -> dict:
    """
    Fits V2 weather-deviation model (`1 + Wind + Rain`) with non-positive slope bounds
    (`beta_wind <= 0`, `beta_rain <= 0`) via bounded least squares.
    """
    n, k = X.shape
    df_model = k - 1
    df_resid = n - k

    res_opt = lsq_linear(X, y, bounds=([-np.inf] * k, V2_UPPER_BOUNDS))
    beta = res_opt.x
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

    coefs = []
    for idx, fname in enumerate(V2_FEATURE_NAMES):
        b_val = float(beta[idx])
        se_val = float(se[idx])
        if idx > 0 and abs(b_val) < 1e-10:
            b_val = 0.0
            t_val = 0.0
            p_val = 1.0
        else:
            t_val = b_val / se_val if se_val > 0 else 0.0
            p_val = float(2.0 * sp_stats.t.sf(abs(t_val), df_resid)) if df_resid > 0 else 1.0
        coefs.append({
            "feature": fname,
            "label": FEATURE_LABELS[fname],
            "coef": round(b_val, 6),
            "std_err": round(se_val, 6),
            "t_stat": round(t_val, 4),
            "p_value": p_val,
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


def fit_v2_model_from_db(cur, horizon: str, schema: str | None = None) -> dict | None:
    """
    Fits the V2 constrained model (`Actual Total - Clean Consensus Median MI O/U ~ 1 + Wind + Rain`,
    non-positive weather slopes) on completed regular/postseason outdoor NFL games (`game_type != 'PRE'`).
    """
    sc = schema or get_db_schema()
    cur.execute(
        f"""
        SELECT
            g.game_id,
            g.season,
            g.total_score,
            w.mean_wind_mph,
            w.mean_rain_in
        FROM {sc}.games g
        JOIN {sc}.weather_snapshots w ON w.game_id = g.game_id AND w.horizon = %s
        WHERE g.indoor_outdoor = 'Outdoors'
          AND COALESCE(g.game_type, 'REG') != 'PRE'
          AND g.total_score IS NOT NULL
          AND w.mean_wind_mph IS NOT NULL
          AND w.mean_rain_in IS NOT NULL
        ORDER BY g.kickoff_ts ASC
        """,
        (horizon,),
    )
    g_rows = cur.fetchall()
    if len(g_rows) < 25:
        return None

    gids = [int(r["game_id"]) for r in g_rows]
    cur.execute(
        f"""
        SELECT game_id, sportsbook, total_line, over_odds, under_odds
        FROM {sc}.odds_snapshots
        WHERE horizon = %s AND game_id = ANY(%s)
        """,
        (horizon, gids),
    )
    odds_by_gid = defaultdict(list)
    for r in cur.fetchall():
        odds_by_gid[int(r["game_id"])].append(dict(r))

    X_list = []
    y_list = []
    seasons = set()
    for r in g_rows:
        gid = int(r["game_id"])
        _, clean_med = clean_odds_rows_v2(odds_by_gid.get(gid, []))
        if clean_med is None:
            continue
        X_list.append([1.0, float(r["mean_wind_mph"]), float(r["mean_rain_in"])])
        y_list.append(float(r["total_score"]) - clean_med)
        seasons.add(int(r["season"]))

    if len(X_list) < 25:
        return None

    X = np.array(X_list, dtype=np.float64)
    y = np.array(y_list, dtype=np.float64)
    res = fit_v2_constrained_arrays(X, y)
    res["horizon"] = horizon
    res["model_version"] = "v2"
    res["seasons_covered"] = sorted(seasons)
    res["min_ev_pct"] = V2_MIN_EV_PCT
    res["weather_threshold"] = V2_WEATHER_THRESHOLD
    return res


def _save_model_run_if_changed(cur, sc: str, now_iso: str, model_version: str, horizon: str, m: dict) -> None:
    cur.execute(
        f"""
        SELECT n_games, r2 FROM {sc}.model_runs
        WHERE model_version = %s AND horizon = %s
        ORDER BY id DESC LIMIT 1
        """,
        (model_version, horizon),
    )
    prev = cur.fetchone()
    if prev is None or prev["n_games"] != m["n_games"] or abs(float(prev["r2"]) - float(m["r2"])) > 1e-9:
        cur.execute(
            f"""
            INSERT INTO {sc}.model_runs (ran_at, model_version, horizon, n_games, r2, adj_r2, f_stat, f_pval, coefficients_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                now_iso, model_version, horizon, m["n_games"], m["r2"], m["adj_r2"],
                m["f_stat"], m["f_pval"], json.dumps(m["coefficients"]),
            ),
        )


# ---------------- Live Dual (V2 + V1) Evaluation & Settlement ----------------

def evaluate_and_update_bets_and_models(conn_string: str | None = None) -> dict:
    """
    1. Refits both V2 and V1 4d & 2d models on completed outdoor games and logs `model_runs`.
    2. Settles any pending V2 and V1 bets whose games now have final scores.
    3. Evaluates upcoming outdoor games inside the single-shot 96h (94.0–96.5h) and
       48h (46.0–48.5h) windows independently for V2 (`v2_4d_under`, `v2_2d_under`)
       and V1 (`4d_under_0.5`, `2d_both_0.5`).
    4. Returns V2 triggers in `new_bets` / `new_bets_v2` (for email notifications) while
       tracking V1 triggers separately in `new_bets_v1` (no email notifications).
    """
    sc = get_db_schema()
    now_iso = utc_now_iso()
    now_ts = int(time.time())
    new_bets_v2 = []
    new_bets_v1 = []
    bets_settled = 0

    with db_session(conn_string) as (_, cur):
        models_v2 = {}
        models_v1 = {}
        for h in ("4d", "2d"):
            m2 = fit_v2_model_from_db(cur, h, schema=sc)
            if m2:
                models_v2[h] = m2
                _save_model_run_if_changed(cur, sc, now_iso, "v2", h, m2)

            m1 = fit_ols_model_from_db(cur, h, schema=sc)
            if m1:
                models_v1[h] = m1
                _save_model_run_if_changed(cur, sc, now_iso, "v1", h, m1)

        # 1. Settle pending bets (both V2 and V1) for finished games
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

        # 2. Fetch upcoming outdoor games
        cur.execute(
            f"""
            SELECT game_id, game_type, away_team, home_team, kickoff_utc, kickoff_ts, venue_name
            FROM {sc}.games
            WHERE indoor_outdoor = 'Outdoors'
              AND status != 'final'
              AND kickoff_ts > %s
            """,
            (now_ts,),
        )
        upcoming = cur.fetchall()

        v2_specs = [
            ("v2_4d_under", "4d", 94.0, 96.5),
            ("v2_2d_under", "2d", 46.0, 48.5),
        ]
        v1_specs = [
            ("4d_under_0.5", "4d", True, False, 94.0, 96.5),
            ("2d_both_0.5", "2d", True, True, 46.0, 48.5),
        ]

        for ug in upcoming:
            gid = int(ug["game_id"])
            gtype = str(ug.get("game_type") or "REG").upper()
            hours_to_ko = round((ug["kickoff_ts"] - now_ts) / 3600.0, 2)

            # ---- Evaluate V2 Strategies (Regular & Postseason only, Unders only, EV-gated) ----
            if gtype != "PRE":
                for strat_name, horizon, min_hours, max_hours in v2_specs:
                    if horizon not in models_v2:
                        continue
                    if not (min_hours <= hours_to_ko <= max_hours):
                        continue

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
                    if not w or w["mean_wind_mph"] is None or w["mean_rain_in"] is None:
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
                    cleaned_rows, clean_med = clean_odds_rows_v2(o_rows)
                    if not cleaned_rows or clean_med is None:
                        continue

                    m2 = models_v2[horizon]
                    pred_dev = predict_deviation(m2, float(w["mean_wind_mph"]), float(w["mean_rain_in"]))
                    sigma = float(m2.get("rmse") or V2_DEFAULT_SIGMA)
                    mu_hat = clean_med + pred_dev

                    best = None
                    ev_val = None
                    side = None
                    if pred_dev <= -V2_WEATHER_THRESHOLD:
                        cand_book = select_best_book_v2(cleaned_rows, "Under", mu_hat=mu_hat, sigma=sigma)
                        if cand_book:
                            ev_val = cand_book["ev_pct"]
                            if ev_val >= V2_MIN_EV_PCT:
                                side = "Under"
                                best = cand_book

                    decision = "bet" if (side and best) else "no_bet"

                    cur.execute(
                        f"""
                        INSERT INTO {sc}.strategy_evaluations (
                            game_id, model_version, strategy, horizon, evaluated_at,
                            hours_to_kickoff, predicted_deviation, ev_pct, decision
                        ) VALUES (%s, 'v2', %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (game_id, strategy) DO NOTHING
                        """,
                        (
                            gid, strat_name, horizon, now_iso, hours_to_ko,
                            round(pred_dev, 4), round(ev_val, 4) if ev_val is not None else None, decision,
                        ),
                    )

                    if decision != "bet":
                        continue

                    w_snow = round(float(w["mean_snow_in"]), 4) if w["mean_snow_in"] is not None else None
                    w_temp = round(float(w["mean_temp_f"]), 2) if w["mean_temp_f"] is not None else None

                    cur.execute(
                        f"""
                        INSERT INTO {sc}.bets (
                            game_id, model_version, strategy, horizon, side, sportsbook, line, american_odds,
                            mean_market_line, predicted_deviation, ev_pct, pred_wind_mph, pred_rain_in,
                            pred_snow_in, pred_temp_f, stake, status, pnl, is_historical_cv, created_at
                        ) VALUES (%s, 'v2', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', NULL, 0, %s)
                        ON CONFLICT (game_id, strategy) DO NOTHING
                        """,
                        (
                            gid, strat_name, horizon, side, best["sportsbook"],
                            best["line"], best["american_odds"], round(clean_med, 2),
                            round(pred_dev, 4), round(best["ev_pct"], 2),
                            round(float(w["mean_wind_mph"]), 2),
                            round(float(w["mean_rain_in"]), 4),
                            w_snow, w_temp,
                            DEFAULT_STAKE, now_iso,
                        ),
                    )
                    new_bets_v2.append({
                        "game_id": gid,
                        "model_version": "v2",
                        "matchup": f"{ug['away_team']} @ {ug['home_team']}",
                        "venue_name": ug["venue_name"],
                        "kickoff_utc": ug["kickoff_utc"],
                        "strategy": strat_name,
                        "side": side,
                        "sportsbook": sportsbook_display_name(best["sportsbook"]),
                        "line": best["line"],
                        "american_odds": best["american_odds"],
                        "predicted_deviation": round(pred_dev, 3),
                        "ev_pct": round(best["ev_pct"], 2),
                        "pred_wind_mph": round(float(w["mean_wind_mph"]), 2),
                        "pred_rain_in": round(float(w["mean_rain_in"]), 4),
                        "pred_snow_in": w_snow,
                        "pred_temp_f": w_temp,
                        "stake": DEFAULT_STAKE,
                    })

            # ---- Evaluate V1 Legacy Strategies (Preserved identically for admin tracking) ----
            for strat_name, horizon, allow_under, allow_over, min_hours, max_hours in v1_specs:
                if horizon not in models_v1:
                    continue
                if not (min_hours <= hours_to_ko <= max_hours):
                    continue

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
                    models_v1[horizon],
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

                cur.execute(
                    f"""
                    INSERT INTO {sc}.strategy_evaluations (
                        game_id, model_version, strategy, horizon, evaluated_at, hours_to_kickoff,
                        predicted_deviation, decision
                    ) VALUES (%s, 'v1', %s, %s, %s, %s, %s, %s)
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
                        game_id, model_version, strategy, horizon, side, sportsbook, line, american_odds,
                        mean_market_line, predicted_deviation, pred_wind_mph, pred_rain_in,
                        pred_snow_in, pred_temp_f, stake, status, pnl, is_historical_cv, created_at
                    ) VALUES (%s, 'v1', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', NULL, 0, %s)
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
                new_bets_v1.append({
                    "game_id": gid,
                    "model_version": "v1",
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
        "new_bets_created": len(new_bets_v2),
        "new_bets_v1_created": len(new_bets_v1),
        "bets_settled": bets_settled,
        "new_bets": new_bets_v2,
        "new_bets_v2": new_bets_v2,
        "new_bets_v1": new_bets_v1,
    }


def compute_upcoming_watchlist(
    cur,
    models: dict,
    schema: str | None = None,
    model_version: str = "v2",
) -> list[dict]:
    """
    Shows upcoming outdoor NFL games over the next 14 days with their latest scraped
    MI sportsbook totals, Open-Meteo weather forecast, live projected 4d/2d deviations,
    and locked bet/evaluation statuses for the requested `model_version` ('v2' or 'v1').
    """
    sc = schema or get_db_schema()
    mv = "v1" if str(model_version).lower() == "v1" else "v2"
    strat_4d = "4d_under_0.5" if mv == "v1" else "v2_4d_under"
    strat_2d = "2d_both_0.5" if mv == "v1" else "v2_2d_under"

    now_ts = int(time.time())
    pre_filter = "" if mv == "v1" else "AND COALESCE(game_type, 'REG') != 'PRE'"
    cur.execute(
        f"""
        SELECT game_id, season, week, game_type, game_date, kickoff_utc, kickoff_ts,
               away_team, home_team, venue_name, venue_lat, venue_lon, roof_type, status
        FROM {sc}.games
        WHERE indoor_outdoor = 'Outdoors'
          AND status != 'final'
          {pre_filter}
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
        SELECT game_id, strategy, side, sportsbook, line, american_odds, predicted_deviation, ev_pct
        FROM {sc}.bets
        WHERE game_id = ANY(%s) AND model_version = %s
        """,
        (gids, mv),
    )
    for r in cur.fetchall():
        bets_by_game[int(r["game_id"])].append(dict(r))

    evals_by_game = defaultdict(dict)
    cur.execute(
        f"""
        SELECT game_id, strategy, decision, hours_to_kickoff, predicted_deviation, ev_pct
        FROM {sc}.strategy_evaluations
        WHERE game_id = ANY(%s) AND model_version = %s
        """,
        (gids, mv),
    )
    for r in cur.fetchall():
        evals_by_game[int(r["game_id"])][r["strategy"]] = dict(r)

    out = []
    for g in games:
        gid = int(g["game_id"])
        hours_to_ko = round((g["kickoff_ts"] - now_ts) / 3600.0, 1)

        w_map = weather_by_game.get(gid, {})
        w = w_map.get("latest") or w_map.get("2d") or w_map.get("4d")

        o_map = odds_by_game.get(gid, {})
        o_rows = o_map.get("latest") or o_map.get("2d") or o_map.get("4d") or []

        existing_bets = bets_by_game.get(gid, [])

        pred_4d = None
        pred_2d = None
        if mv == "v2":
            if w and w["mean_wind_mph"] is not None and w["mean_rain_in"] is not None:
                if "4d" in models:
                    pred_4d = round(predict_deviation(models["4d"], w["mean_wind_mph"], w["mean_rain_in"]), 3)
                if "2d" in models:
                    pred_2d = round(predict_deviation(models["2d"], w["mean_wind_mph"], w["mean_rain_in"]), 3)
        else:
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

        signal_horizon = None
        if strat_2d in bets_by_strat:
            signal_horizon = "2d"
        elif strat_4d in bets_by_strat:
            signal_horizon = "4d"
        elif strat_2d in evals_map:
            signal_horizon = "2d"
        elif strat_4d in evals_map:
            signal_horizon = "4d"

        if signal_horizon and o_map.get(signal_horizon):
            best_odds_rows = o_map[signal_horizon]
            best_odds_source = signal_horizon
        else:
            best_odds_rows = o_rows
            best_odds_source = "latest" if o_map.get("latest") else ("2d" if o_map.get("2d") else ("4d" if o_map.get("4d") else None))

        ev_4d = None
        ev_2d = None
        if mv == "v2":
            cleaned_live, clean_med_live = clean_odds_rows_v2(o_rows)
            mean_line = round(clean_med_live, 2) if clean_med_live is not None else None
            num_books = len(cleaned_live)

            cleaned_best, clean_med_best = clean_odds_rows_v2(best_odds_rows)
            ref_dev = pred_2d if (best_odds_source == "2d" or (hours_to_ko <= 60 and pred_2d is not None)) else pred_4d
            ref_mod = models.get("2d") if (best_odds_source == "2d" or hours_to_ko <= 60) else models.get("4d")
            ref_sig = float((ref_mod or {}).get("rmse") or V2_DEFAULT_SIGMA)
            mu_best = (clean_med_best + (ref_dev if ref_dev is not None else 0.0)) if clean_med_best is not None else None

            best_under = (
                select_best_book_v2(cleaned_best, "Under", mu_hat=mu_best, sigma=ref_sig)
                if (cleaned_best and mu_best is not None) else None
            )
            best_over = None

            if clean_med_live is not None and cleaned_live:
                if pred_4d is not None and "4d" in models:
                    b4 = select_best_book_v2(
                        cleaned_live, "Under",
                        mu_hat=clean_med_live + pred_4d,
                        sigma=float(models["4d"].get("rmse") or V2_DEFAULT_SIGMA),
                    )
                    ev_4d = round(b4["ev_pct"], 2) if b4 else None
                if pred_2d is not None and "2d" in models:
                    b2 = select_best_book_v2(
                        cleaned_live, "Under",
                        mu_hat=clean_med_live + pred_2d,
                        sigma=float(models["2d"].get("rmse") or V2_DEFAULT_SIGMA),
                    )
                    ev_2d = round(b2["ev_pct"], 2) if b2 else None
        else:
            best_under = select_best_book(best_odds_rows, "Under") if best_odds_rows else None
            best_over = select_best_book(best_odds_rows, "Over") if best_odds_rows else None
            mean_line = round(float(np.mean([float(r["total_line"]) for r in o_rows])), 2) if o_rows else None
            num_books = len(o_rows)

        active_bet = bets_by_strat.get(strat_2d) or bets_by_strat.get(strat_4d)
        if active_bet and not (signal_horizon and o_map.get(signal_horizon)):
            bet_pick = {
                "sportsbook": active_bet["sportsbook"],
                "line": float(active_bet["line"]),
                "american_odds": float(active_bet["american_odds"]),
                "ev_pct": active_bet.get("ev_pct"),
            }
            if active_bet["side"] == "Under":
                best_under = bet_pick
            elif active_bet["side"] == "Over":
                best_over = bet_pick
            best_odds_source = "2d" if active_bet["strategy"] == strat_2d else "4d"

        best_odds_captured_at = (
            max((r.get("captured_at") for r in best_odds_rows if r.get("captured_at")), default=None)
            if best_odds_rows else None
        )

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

        status_4d = _horizon_status(strat_4d, "4d", 96.0, 94.0, 96.5)
        status_2d = _horizon_status(strat_2d, "2d", 48.0, 46.0, 48.5)

        out.append({
            "game_id": gid,
            "model_version": mv,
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
            "num_books": num_books,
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
            "ev_4d": ev_4d,
            "ev_2d": ev_2d,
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


def _compute_risk_of_ruin(
    settled_bets: list[dict],
    custom_bankroll: float = 5000.0,
    unit_stake: float = 100.0,
    model_version: str = "v2",
) -> dict:
    """
    Computes empirical Risk of Ruin (RoR) using weekly-block bootstrap Monte Carlo
    (20,000 simulated 5-season = 100-active-week paths), a two-stage hierarchical
    bootstrap capturing estimation uncertainty in true EV (`ror_uncertain_5yr`),
    closed-form infinite-horizon diffusion RoR, and a 50%-edge haircut stress test.
    """
    mv = "v1" if str(model_version).lower() == "v1" else "v2"
    if not settled_bets:
        return {
            "model_version": mv,
            "profiles": [],
            "table": [],
            "bankrolls": STANDARD_BANKROLLS,
            "unit_stake": unit_stake,
        }

    scale = float(unit_stake) / DEFAULT_STAKE
    bankroll_grid = sorted(set(STANDARD_BANKROLLS + [int(round(custom_bankroll))]))

    df = pd.DataFrame(settled_bets)
    df["pnl_scaled"] = df["pnl"].astype(float) * scale
    df["stake_scaled"] = df["stake"].astype(float) * scale
    df["week_key"] = [_bet_week_key(r) for r in settled_bets]

    if mv == "v2":
        subsets = [
            ("v2_4d_under", "4d Unders (V2)", df[df["strategy"] == "v2_4d_under"]),
            ("v2_2d_under", "2d Unders (V2)", df[df["strategy"] == "v2_2d_under"]),
            ("combined", "Combined V2 (4d + 2d Unders)", df),
        ]
    else:
        subsets = [
            ("4d_under_0.5", "4d 0.5 Unders Only", df[df["strategy"] == "4d_under_0.5"]),
            ("2d_both_0.5", "2d 0.5 Both (O+U)", df[df["strategy"] == "2d_both_0.5"]),
            ("combined", "Combined V1 (4d U + 2d Both)", df),
        ]

    rng = np.random.default_rng(2026)
    n_sims = 20_000
    n_weeks = 100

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
        n_hist_wks = len(wk_pnls)
        mean_wk = float(np.mean(wk_pnls))

        idx_sim = rng.integers(0, n_hist_wks, size=(n_sims, n_weeks))
        sim_pnls = wk_pnls[idx_sim]
        sim_stakes = wk_stakes[idx_sim]
        sim_pnls_half = sim_pnls - 0.5 * mean_wk

        # Two-stage hierarchical bootstrap: draw each path's latent population distribution
        # by resampling the W historical weeks once per path (SD of path mean = SE of sample mean)
        pool_idx = rng.integers(0, n_hist_wks, size=(n_sims, n_hist_wks))
        pick_pos = rng.integers(0, n_hist_wks, size=(n_sims, n_weeks))
        unc_idx = np.take_along_axis(pool_idx, pick_pos, axis=1)
        sim_pnls_unc = wk_pnls[unc_idx]

        cum_after = np.cumsum(sim_pnls, axis=1)
        cum_before = np.hstack([np.zeros((n_sims, 1)), cum_after[:, :-1]])
        min_post = cum_after.min(axis=1)
        min_margin = (cum_before - sim_stakes).min(axis=1)

        cum_after_half = np.cumsum(sim_pnls_half, axis=1)
        min_post_half = cum_after_half.min(axis=1)

        cum_after_unc = np.cumsum(sim_pnls_unc, axis=1)
        min_post_unc = cum_after_unc.min(axis=1)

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
            ror_uncertain_5yr = float((b_val + min_post_unc <= 0).mean() * 100.0)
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
                "ror_uncertain_5yr": round(ror_uncertain_5yr, 2),
                "ror_margin_5yr": round(ror_margin_5yr, 2),
                "ror_infinite": round(min(ror_inf, 100.0), 2),
                "ror_half_edge_5yr": round(ror_half_5yr, 2),
                "ror_half_edge_inf": round(min(ror_half_inf, 100.0), 2),
            })

    return {
        "model_version": mv,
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
    model_version: str = "v2",
) -> dict:
    """
    Computes live refitted models, actual bet performance (overall, live-only,
    by strategy, by season, cumulative equity curve), Risk of Ruin, and upcoming
    outdoor game watchlist directly from PostgreSQL for `model_version` ('v2' or 'v1').
    """
    sc = get_db_schema()
    mv = "v1" if str(model_version).lower() == "v1" else "v2"
    strat_4d = "4d_under_0.5" if mv == "v1" else "v2_4d_under"
    strat_2d = "2d_both_0.5" if mv == "v1" else "v2_2d_under"

    with db_session(conn_string) as (_, cur):
        cur.execute(
            f"""
            SELECT
                (SELECT COUNT(*) FROM {sc}.bets WHERE model_version = %s) AS n_bets,
                (SELECT MAX(COALESCE(settled_at, created_at)) FROM {sc}.bets WHERE model_version = %s) AS last_bet_ts,
                (SELECT COUNT(*) FROM {sc}.games WHERE status = 'final') AS n_final_games,
                (SELECT MAX(finished_at) FROM {sc}.scrape_runs) AS last_scrape_ts
            """,
            (mv, mv),
        )
        wm = cur.fetchone()
        cache_key = (
            mv, wm["n_bets"], wm["last_bet_ts"], wm["n_final_games"], wm["last_scrape_ts"],
            round(float(custom_bankroll), 2), round(float(unit_stake), 2),
        )
        if cache_key in _STATS_CACHE:
            return _STATS_CACHE[cache_key]

        # 1. Live refitted models for the requested version
        models = {}
        for h in ("4d", "2d"):
            m = fit_v2_model_from_db(cur, h, schema=sc) if mv == "v2" else fit_ols_model_from_db(cur, h, schema=sc)
            if m:
                models[h] = m

        # 2. Fetch bets strictly for this model_version
        cur.execute(
            f"""
            SELECT b.*, g.season, g.week, g.game_type, g.game_date, g.kickoff_utc, g.kickoff_ts,
                   g.away_team, g.home_team, g.away_score, g.home_score, g.total_score,
                   g.venue_name, g.status AS game_status
            FROM {sc}.bets b
            JOIN {sc}.games g ON g.game_id = b.game_id
            WHERE b.model_version = %s
            ORDER BY g.kickoff_ts ASC, b.id ASC
            """,
            (mv,),
        )
        bet_rows = [dict(r) for r in cur.fetchall()]

        settled_all = [r for r in bet_rows if r["status"] in ("won", "lost", "push")]
        live_bets = [r for r in bet_rows if r["is_historical_cv"] == 0]
        hist_bets = [r for r in bet_rows if r["is_historical_cv"] == 1]

        by_strat_4d = _summarize_bet_group([r for r in bet_rows if r["strategy"] == strat_4d])
        by_strat_2d = _summarize_bet_group([r for r in bet_rows if r["strategy"] == strat_2d])

        perf = {
            "model_version": mv,
            "strategy_keys": {"strat_4d": strat_4d, "strat_2d": strat_2d},
            "combined": _summarize_bet_group(bet_rows),
            "live_only": _summarize_bet_group(live_bets),
            "historical_cv": _summarize_bet_group(hist_bets),
            "by_strategy": {
                strat_4d: by_strat_4d,
                strat_2d: by_strat_2d,
                "strat_4d": by_strat_4d,
                "strat_2d": by_strat_2d,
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
            yr_4d = [r for r in yr_all if r["strategy"] == strat_4d]
            yr_2d = [r for r in yr_all if r["strategy"] == strat_2d]
            sum_4d = _summarize_bet_group(yr_4d)
            sum_2d = _summarize_bet_group(yr_2d)
            by_season.append({
                "season": yr,
                "combined": _summarize_bet_group(yr_all),
                strat_4d: sum_4d,
                strat_2d: sum_2d,
                "strat_4d": sum_4d,
                "strat_2d": sum_2d,
            })
        perf["by_season"] = by_season

        eq_by_date = defaultdict(lambda: {"4d": 0.0, "2d": 0.0, "combined": 0.0, "bets": 0})
        for r in settled_all:
            d = r["game_date"]
            p = float(r["pnl"] or 0.0)
            eq_by_date[d]["combined"] += p
            eq_by_date[d]["bets"] += 1
            if r["strategy"] == strat_4d:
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
        ror = _compute_risk_of_ruin(
            settled_all, custom_bankroll=custom_bankroll, unit_stake=unit_stake, model_version=mv
        )

        # 4. Upcoming outdoor watchlist
        watchlist = compute_upcoming_watchlist(cur, models, schema=sc, model_version=mv)

        # 5. DB overview counts
        pre_clause = "" if mv == "v1" else "AND COALESCE(game_type, 'REG') != 'PRE'"
        cur.execute(
            f"""
            SELECT
                (SELECT COUNT(*) FROM {sc}.games) AS total_games,
                (SELECT COUNT(*) FROM {sc}.games WHERE indoor_outdoor = 'Outdoors' AND status = 'final' {pre_clause}) AS completed_outdoor_games,
                (SELECT COUNT(*) FROM {sc}.odds_snapshots) AS total_odds_snapshots,
                (SELECT COUNT(*) FROM {sc}.weather_snapshots) AS total_weather_snapshots
            """
        )
        counts = cur.fetchone()
        cur.execute(f"SELECT * FROM {sc}.scrape_runs ORDER BY id DESC LIMIT 1")
        last_scrape = cur.fetchone()

        result = {
            "model_version": mv,
            "generated_at": utc_now_iso(),
            "db_summary": dict(counts),
            "last_scrape": dict(last_scrape) if last_scrape else None,
            "models": models,
            "performance": perf,
            "risk_of_ruin": ror,
            "watchlist": watchlist,
        }
        if len(_STATS_CACHE) >= 32:
            _STATS_CACHE.clear()
        _STATS_CACHE[cache_key] = result
        return result
