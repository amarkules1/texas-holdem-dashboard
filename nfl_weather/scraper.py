"""
Hourly production scraper backed by PostgreSQL (`nfl_weather` schema):
1. Scrapes Sportsbook Review (SBR) live NFL totals pages (previous week, current week,
   next week) restricted strictly to the 8 Michigan-licensed sportsbooks.
2. Scrapes ESPN NFL Scoreboard API across recent and upcoming dates (-6d to +14d)
   for official final scores, game status, week numbers, and venue details.
3. Fetches batched hourly weather forecasts & recent observed actuals from Open-Meteo
   for all upcoming/recent outdoor NFL stadiums in a single API call.
4. Stores snapshots into PostgreSQL and triggers OLS refit, bet grading/creation,
   and Resend email alerts.
"""
import datetime
import json
import re
import time

import requests

from nfl_weather.db import db_session, get_db_schema
from nfl_weather.venues import MI_SPORTSBOOKS, norm_team, resolve_venue

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}

FOUR_DAY_WINDOW = (94.0, 96.5)    # single-shot check at the 96h (4-day) mark
TWO_DAY_WINDOW = (46.0, 48.5)     # single-shot check at the 48h (2-day) mark


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(val: str | None) -> datetime.datetime | None:
    if not val:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _parse_week_num(week_str: str | None) -> tuple[int | None, str]:
    if not week_str:
        return None, "REG"
    s = str(week_str).strip()
    m = re.search(r"(\d+)", s)
    if m:
        w = int(m.group(1))
        if "pre" in s.lower() or "hof" in s.lower():
            return w, "PRE"
        return w, "REG"
    low = s.lower()
    if "wild" in low:
        return 19, "POST"
    if "div" in low:
        return 20, "POST"
    if "conf" in low:
        return 21, "POST"
    if "super" in low:
        return 22, "POST"
    return None, "REG"


def _fetch_sbr_totals_page(week_param: str | None = None) -> tuple[str | None, list[dict]]:
    base = "https://www.sportsbookreview.com/betting-odds/nfl-football/totals/full-game/"
    url = f"{base}?week={week_param}" if week_param else base
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text)
    if not m:
        return None, []
    data = json.loads(m.group(1))
    pp = data.get("props", {}).get("pageProps") or {}
    week_label = pp.get("week")
    rows = []
    for tbl in pp.get("oddsTables") or []:
        model = tbl.get("oddsTableModel") or {}
        for gr in model.get("gameRows") or []:
            rows.append(gr)
    return week_label, rows


def scrape_sbr_upcoming_and_recent() -> tuple[list[dict], list[str]]:
    """
    Scrapes the current SBR NFL totals week plus previous week and next week
    (to capture games entering the 4-day window and recently completed games).
    """
    warnings = []
    collected = {}  # game_id -> record

    try:
        curr_week_label, curr_rows = _fetch_sbr_totals_page(None)
    except Exception as e:
        return [], [f"SBR current week fetch failed: {e}"]

    pages_to_process = [(curr_week_label, curr_rows)]

    w_num, gtype = _parse_week_num(curr_week_label)
    if w_num is not None and gtype == "REG":
        candidates = []
        if w_num > 1:
            candidates.append(f"Week{w_num - 1}")
        if w_num < 18:
            candidates.append(f"Week{w_num + 1}")
        elif w_num == 18:
            candidates.append("WildCard")
        for cand in candidates:
            try:
                wl, rows = _fetch_sbr_totals_page(cand)
                if rows:
                    pages_to_process.append((wl or cand, rows))
            except Exception as e:
                warnings.append(f"SBR {cand} fetch warning: {e}")

    for week_label, game_rows in pages_to_process:
        wk_num, g_type = _parse_week_num(week_label)
        for gr in game_rows:
            gv = gr.get("gameView") or {}
            if gv.get("leagueName") != "NFL":
                continue
            gid = gv.get("gameId")
            ko_dt = parse_iso_utc(gv.get("startDate"))
            if not gid or not ko_dt:
                continue

            away = norm_team((gv.get("awayTeam") or {}).get("shortName"))
            home = norm_team((gv.get("homeTeam") or {}).get("shortName"))
            if not away or not home:
                continue

            season = ko_dt.year - 1 if ko_dt.month <= 2 else ko_dt.year

            status_text = str(gv.get("gameStatusText") or "").strip().lower()
            raw_status = str(gv.get("status") or "").strip()
            a_score = gv.get("awayTeamScore")
            h_score = gv.get("homeTeamScore")

            if status_text in ("final", "final/ot", "f/ot", "completed") or raw_status == "3":
                status = "final"
            elif status_text in ("", "scheduled", "pre-game") or raw_status in ("1", ""):
                status = "scheduled"
            else:
                status = "in_progress"

            mi_books = {}
            for ov in gr.get("oddsViews") or []:
                if not ov:
                    continue
                book = str(ov.get("sportsbook") or "").strip().lower()
                if book not in MI_SPORTSBOOKS:
                    continue
                cl = ov.get("currentLine") or ov.get("openingLine") or {}
                total_line = cl.get("total")
                over_odds = cl.get("overOdds")
                under_odds = cl.get("underOdds")
                if total_line is None:
                    continue
                try:
                    total_line = float(total_line)
                    over_odds = float(over_odds) if over_odds is not None and float(over_odds) != 0 else None
                    under_odds = float(under_odds) if under_odds is not None and float(under_odds) != 0 else None
                except (TypeError, ValueError):
                    continue
                mi_books[book] = {
                    "total_line": total_line,
                    "over_odds": over_odds,
                    "under_odds": under_odds,
                }

            venue_info = resolve_venue(venue_name=gv.get("venueName"), home_team=home)
            collected[int(gid)] = {
                "game_id": int(gid),
                "season": season,
                "week": wk_num,
                "game_type": g_type,
                "game_date": ko_dt.strftime("%Y-%m-%d"),
                "kickoff_utc": ko_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "kickoff_ts": int(ko_dt.timestamp()),
                "away_team": away,
                "home_team": home,
                "away_score": float(a_score) if status == "final" and a_score is not None else None,
                "home_score": float(h_score) if status == "final" and h_score is not None else None,
                "status": status,
                "mi_books": mi_books,
                **venue_info,
            }

    return list(collected.values()), warnings


def fetch_espn_scoreboard_window(days_back: int = 5, days_ahead: int = 12) -> dict:
    """
    Fetches ESPN NFL scoreboard events over [today - days_back, today + days_ahead]
    keyed by (away_team, home_team) so we get authoritative final scores,
    status, week numbers, and venue names.
    """
    now = datetime.datetime.now(datetime.timezone.utc)
    start_ymd = (now - datetime.timedelta(days=days_back)).strftime("%Y%m%d")
    end_ymd = (now + datetime.timedelta(days=days_ahead)).strftime("%Y%m%d")
    url = (
        f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
        f"?dates={start_ymd}-{end_ymd}&limit=100"
    )
    espn_map = {}
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return espn_map
        data = r.json()
    except Exception:
        return espn_map

    stype_map = {1: "PRE", 2: "REG", 3: "POST"}
    for ev in data.get("events") or []:
        comps = ev.get("competitions") or []
        if not comps:
            continue
        c = comps[0]
        ko_dt = parse_iso_utc(ev.get("date"))
        if not ko_dt:
            continue

        away_t, home_t = "", ""
        away_s, home_s = None, None
        for comp in c.get("competitors") or []:
            abbr = norm_team((comp.get("team") or {}).get("abbreviation"))
            sc = comp.get("score")
            if comp.get("homeAway") == "away":
                away_t, away_s = abbr, sc
            elif comp.get("homeAway") == "home":
                home_t, home_s = abbr, sc

        st = ((c.get("status") or {}).get("type") or {})
        completed = bool(st.get("completed"))
        st_name = str(st.get("name") or "")
        if completed:
            status = "final"
        elif "PROGRESS" in st_name or "HALFTIME" in st_name:
            status = "in_progress"
        else:
            status = "scheduled"

        try:
            a_num = float(away_s) if completed and away_s is not None else None
            h_num = float(home_s) if completed and home_s is not None else None
        except (TypeError, ValueError):
            a_num, h_num = None, None

        week_num = (ev.get("week") or {}).get("number")
        season_info = ev.get("season") or {}
        gtype = stype_map.get(season_info.get("type"), "REG")
        venue_name = (c.get("venue") or {}).get("fullName")

        rec = {
            "kickoff_ts": int(ko_dt.timestamp()),
            "away_score": a_num,
            "home_score": h_num,
            "status": status,
            "week": int(week_num) if week_num is not None else None,
            "game_type": gtype,
            "venue_name": venue_name,
        }
        espn_map.setdefault((away_t, home_t), []).append(rec)

    return espn_map


def _match_espn(game: dict, espn_map: dict) -> dict | None:
    cands = espn_map.get((game["away_team"], game["home_team"])) or []
    best = None
    best_diff = 1e12
    for c in cands:
        diff = abs(c["kickoff_ts"] - game["kickoff_ts"])
        if diff < 36 * 3600 and diff < best_diff:
            best = c
            best_diff = diff
    return best


def fetch_open_meteo_batched(games_list: list[dict]) -> dict[int, dict]:
    """
    Fetches hourly weather forecasts + last 5 days of observed weather from Open-Meteo
    in ONE single batched multi-coordinate request for all games with valid lat/lon
    within [-5d, +13d] of now.
    """
    now_ts = int(time.time())
    eligible = [
        g for g in games_list
        if g.get("venue_lat") is not None
        and g.get("venue_lon") is not None
        and (now_ts - 5 * 86400) <= g["kickoff_ts"] <= (now_ts + 13 * 86400)
    ]
    if not eligible:
        return {}

    unique_coords = []
    coord_to_idx = {}
    for g in eligible:
        key = (round(float(g["venue_lat"]), 4), round(float(g["venue_lon"]), 4))
        if key not in coord_to_idx:
            coord_to_idx[key] = len(unique_coords)
            unique_coords.append(key)

    lats = ",".join(str(c[0]) for c in unique_coords)
    lons = ",".join(str(c[1]) for c in unique_coords)
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lats}&longitude={lons}"
        "&hourly=temperature_2m,rain,snowfall,wind_speed_10m"
        "&models=best_match,gfs_global"
        "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch"
        "&timezone=UTC&forecast_days=14&past_days=5"
    )
    r = requests.get(url, timeout=25)
    r.raise_for_status()
    payload = r.json()
    responses = payload if isinstance(payload, list) else [payload]

    def _parse_model_tmap(h: dict, suffix: str) -> dict:
        times = h.get("time") or []
        temps = h.get(f"temperature_2m{suffix}") or []
        winds = h.get(f"wind_speed_10m{suffix}") or []
        rains = h.get(f"rain{suffix}") or []
        snows = h.get(f"snowfall{suffix}") or []
        tmap = {}
        for i, ts_str in enumerate(times):
            dt = parse_iso_utc(ts_str + ":00Z" if len(ts_str) == 16 else ts_str)
            if dt:
                tmap[int(dt.timestamp())] = (
                    temps[i] if i < len(temps) else None,
                    winds[i] if i < len(winds) else None,
                    rains[i] if i < len(rains) else None,
                    snows[i] if i < len(snows) else None,
                )
        return tmap

    hourly_by_idx = {}
    for idx, resp in enumerate(responses):
        h = resp.get("hourly") or {}
        hourly_by_idx[idx] = {
            "best_match": _parse_model_tmap(h, "_best_match"),
            "gfs_global": _parse_model_tmap(h, "_gfs_global"),
        }

    def _sample_game_weather(tmap: dict, ko_ts: int) -> dict | None:
        def sample_hour(target_ts: int):
            rounded = int(round(target_ts / 3600.0) * 3600)
            return tmap.get(rounded)

        s_ko = sample_hour(ko_ts)
        s_ht = sample_hour(ko_ts + 5400)
        s_end = sample_hour(ko_ts + 10800)
        samples = [s for s in (s_ko, s_ht, s_end) if s is not None]
        if not samples:
            return None

        def avg_idx(k):
            vals = [float(s[k]) for s in samples if s[k] is not None]
            return round(sum(vals) / len(vals), 4) if vals else None

        return {
            "kickoff_temp_f": float(s_ko[0]) if s_ko and s_ko[0] is not None else None,
            "halftime_temp_f": float(s_ht[0]) if s_ht and s_ht[0] is not None else None,
            "end_temp_f": float(s_end[0]) if s_end and s_end[0] is not None else None,
            "mean_temp_f": avg_idx(0),
            "mean_wind_mph": avg_idx(1),
            "mean_rain_in": avg_idx(2),
            "mean_snow_in": avg_idx(3),
        }

    out = {}
    for g in eligible:
        key = (round(float(g["venue_lat"]), 4), round(float(g["venue_lon"]), 4))
        model_maps = hourly_by_idx.get(coord_to_idx[key]) or {}
        ko_ts = int(g["kickoff_ts"])
        bm = _sample_game_weather(model_maps.get("best_match") or {}, ko_ts)
        gfs = _sample_game_weather(model_maps.get("gfs_global") or {}, ko_ts)
        if bm or gfs:
            out[g["game_id"]] = {"best_match": bm, "gfs_global": gfs}

    return out


def run_hourly_scrape(conn_string: str | None = None) -> dict:
    """
    Executes one full hourly scrape cycle:
      1. Fetch live SBR MI sportsbook totals & game catalog
      2. Merge ESPN scoreboard scores/status/week metadata
      3. Fetch batched Open-Meteo weather forecasts/actuals
      4. Persist games, odds_snapshots, weather_snapshots to PostgreSQL
      5. Refit OLS models, settle newly finished bets, generate any new 4d/2d bets
    """
    from nfl_weather.model import evaluate_and_update_bets_and_models

    sc = get_db_schema()
    started_at = utc_now_iso()
    now_ts = int(time.time())
    with db_session(conn_string) as (_, cur):
        cur.execute(
            f"INSERT INTO {sc}.scrape_runs (started_at, status) VALUES (%s, 'running') RETURNING id",
            (started_at,),
        )
        run_id = cur.fetchone()["id"]

    try:
        sbr_games, warnings = scrape_sbr_upcoming_and_recent()
        espn_map = fetch_espn_scoreboard_window(days_back=6, days_ahead=14)

        for g in sbr_games:
            em = _match_espn(g, espn_map)
            if em:
                if em["status"] == "final" and em["away_score"] is not None and em["home_score"] is not None:
                    g["status"] = "final"
                    g["away_score"] = em["away_score"]
                    g["home_score"] = em["home_score"]
                elif em["status"] == "in_progress" and g["status"] == "scheduled":
                    g["status"] = "in_progress"
                if em.get("week") is not None:
                    g["week"] = em["week"]
                if em.get("game_type"):
                    g["game_type"] = em["game_type"]
                if em.get("venue_name") and not g.get("stadium_id"):
                    vinfo = resolve_venue(venue_name=em["venue_name"], home_team=g["home_team"])
                    g.update(vinfo)

        with db_session(conn_string) as (_, cur):
            cur.execute(
                f"""
                SELECT game_id, season, week, game_type, game_date, kickoff_utc, kickoff_ts,
                       away_team, home_team, indoor_outdoor, roof_type, stadium_id,
                       venue_name, venue_lat, venue_lon, status
                FROM {sc}.games
                WHERE status != 'final'
                  AND kickoff_ts BETWEEN %s AND %s
                """,
                (now_ts - 14 * 86400, now_ts + 14 * 86400),
            )
            db_pending_games = cur.fetchall()

        sbr_by_id = {g["game_id"]: g for g in sbr_games}
        for row in db_pending_games:
            gid = row["game_id"]
            if gid not in sbr_by_id:
                gdict = dict(row)
                gdict["mi_books"] = {}
                em = _match_espn(gdict, espn_map)
                if em and em["status"] == "final" and em["away_score"] is not None:
                    gdict["status"] = "final"
                    gdict["away_score"] = em["away_score"]
                    gdict["home_score"] = em["home_score"]
                    sbr_by_id[gid] = gdict

        all_games = list(sbr_by_id.values())

        weather_by_gid = {}
        try:
            weather_by_gid = fetch_open_meteo_batched(all_games)
        except Exception as e:
            warnings.append(f"Open-Meteo weather fetch warning: {e}")

        games_updated = 0
        odds_saved = 0
        weather_saved = 0
        captured_at = utc_now_iso()

        with db_session(conn_string) as (_, cur):
            # Batch-fetch already locked evaluations for these games
            all_gids = [int(g["game_id"]) for g in all_games]
            done_evals_by_gid = {}
            if all_gids:
                cur.execute(
                    f"SELECT game_id, horizon FROM {sc}.strategy_evaluations WHERE game_id = ANY(%s)",
                    (all_gids,),
                )
                for r in cur.fetchall():
                    done_evals_by_gid.setdefault(int(r["game_id"]), set()).add(r["horizon"])

            for g in all_games:
                total_score = (
                    float(g["away_score"]) + float(g["home_score"])
                    if g.get("away_score") is not None and g.get("home_score") is not None
                    else None
                )
                cur.execute(
                    f"""
                    INSERT INTO {sc}.games (
                        game_id, season, week, game_type, game_date, kickoff_utc, kickoff_ts,
                        away_team, home_team, away_score, home_score, total_score,
                        indoor_outdoor, roof_type, stadium_id, venue_name, venue_lat, venue_lon,
                        status, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (game_id) DO UPDATE SET
                        week = COALESCE(EXCLUDED.week, {sc}.games.week),
                        game_type = COALESCE(EXCLUDED.game_type, {sc}.games.game_type),
                        kickoff_utc = EXCLUDED.kickoff_utc,
                        kickoff_ts = EXCLUDED.kickoff_ts,
                        away_score = COALESCE(EXCLUDED.away_score, {sc}.games.away_score),
                        home_score = COALESCE(EXCLUDED.home_score, {sc}.games.home_score),
                        total_score = COALESCE(EXCLUDED.total_score, {sc}.games.total_score),
                        status = CASE
                            WHEN EXCLUDED.status = 'final' THEN 'final'
                            WHEN {sc}.games.status = 'final' THEN 'final'
                            ELSE EXCLUDED.status
                        END,
                        venue_name = COALESCE(NULLIF(EXCLUDED.venue_name, ''), {sc}.games.venue_name),
                        venue_lat = COALESCE(EXCLUDED.venue_lat, {sc}.games.venue_lat),
                        venue_lon = COALESCE(EXCLUDED.venue_lon, {sc}.games.venue_lon),
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        g["game_id"], g["season"], g.get("week"), g.get("game_type", "REG"),
                        g["game_date"], g["kickoff_utc"], g["kickoff_ts"],
                        g["away_team"], g["home_team"],
                        g.get("away_score"), g.get("home_score"), total_score,
                        g["indoor_outdoor"], g["roof_type"], g.get("stadium_id"),
                        g.get("venue_name"), g.get("venue_lat"), g.get("venue_lon"),
                        g["status"], captured_at,
                    ),
                )
                games_updated += 1

                hours_to_ko = round((g["kickoff_ts"] - now_ts) / 3600.0, 2)
                done_evals = done_evals_by_gid.get(int(g["game_id"]), set())

                horizons_to_save = []
                if hours_to_ko > 0:
                    horizons_to_save.append("latest")
                    if "4d" not in done_evals and FOUR_DAY_WINDOW[0] <= hours_to_ko <= FOUR_DAY_WINDOW[1]:
                        horizons_to_save.append("4d")
                    if "2d" not in done_evals and TWO_DAY_WINDOW[0] <= hours_to_ko <= TWO_DAY_WINDOW[1]:
                        horizons_to_save.append("2d")
                elif g["status"] == "final":
                    horizons_to_save.append("actual")

                for book, odata in (g.get("mi_books") or {}).items():
                    for h in horizons_to_save:
                        if h == "actual":
                            continue
                        cur.execute(
                            f"""
                            INSERT INTO {sc}.odds_snapshots (
                                game_id, horizon, sportsbook, total_line, over_odds, under_odds,
                                hours_to_kickoff, captured_at
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (game_id, horizon, sportsbook) DO UPDATE SET
                                total_line = EXCLUDED.total_line,
                                over_odds = EXCLUDED.over_odds,
                                under_odds = EXCLUDED.under_odds,
                                hours_to_kickoff = EXCLUDED.hours_to_kickoff,
                                captured_at = EXCLUDED.captured_at
                            """,
                            (
                                g["game_id"], h, book,
                                odata["total_line"], odata["over_odds"], odata["under_odds"],
                                hours_to_ko, captured_at,
                            ),
                        )
                        odds_saved += 1

                wentry = weather_by_gid.get(g["game_id"])
                if wentry:
                    for h in horizons_to_save:
                        # Lock 4d/2d trigger snapshots strictly to NOAA GFS (`gfs_global`)
                        # to match historical training data and avoid HRRR/GFS blend edge cases
                        # near the 46h grace-window floor. Keep `best_match` for `latest`/`actual`.
                        if h in ("4d", "2d"):
                            wdata = wentry.get("gfs_global") or wentry.get("best_match")
                        else:
                            wdata = wentry.get("best_match") or wentry.get("gfs_global")
                        if not wdata:
                            continue
                        cur.execute(
                            f"""
                            INSERT INTO {sc}.weather_snapshots (
                                game_id, horizon, kickoff_temp_f, halftime_temp_f, end_temp_f,
                                mean_temp_f, mean_wind_mph, mean_rain_in, mean_snow_in,
                                hours_to_kickoff, captured_at
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (game_id, horizon) DO UPDATE SET
                                kickoff_temp_f = EXCLUDED.kickoff_temp_f,
                                halftime_temp_f = EXCLUDED.halftime_temp_f,
                                end_temp_f = EXCLUDED.end_temp_f,
                                mean_temp_f = EXCLUDED.mean_temp_f,
                                mean_wind_mph = EXCLUDED.mean_wind_mph,
                                mean_rain_in = EXCLUDED.mean_rain_in,
                                mean_snow_in = EXCLUDED.mean_snow_in,
                                hours_to_kickoff = EXCLUDED.hours_to_kickoff,
                                captured_at = EXCLUDED.captured_at
                            """,
                            (
                                g["game_id"], h,
                                wdata["kickoff_temp_f"], wdata["halftime_temp_f"], wdata["end_temp_f"],
                                wdata["mean_temp_f"], wdata["mean_wind_mph"],
                                wdata["mean_rain_in"], wdata["mean_snow_in"],
                                hours_to_ko, captured_at,
                            ),
                        )
                        weather_saved += 1

        model_res = evaluate_and_update_bets_and_models(conn_string=conn_string)

        email_res = {"attempted": 0, "sent": 0, "failed": 0}
        if model_res["new_bets"]:
            try:
                from nfl_weather.notifier import send_bet_trigger_alerts
                email_res = send_bet_trigger_alerts(model_res["new_bets"], conn_string=conn_string)
                if email_res.get("failed"):
                    warnings.append(f"Email alert partial failure: {'; '.join(email_res.get('errors') or [])}")
            except Exception as exc:
                warnings.append(f"Email alert error: {exc}")

        finished_at = utc_now_iso()
        msg = "OK" if not warnings else "; ".join(warnings)
        with db_session(conn_string) as (_, cur):
            cur.execute(
                f"""
                UPDATE {sc}.scrape_runs
                SET finished_at = %s, status = 'success', games_updated = %s, odds_rows_saved = %s,
                    weather_rows_saved = %s, new_bets_created = %s, bets_settled = %s, message = %s
                WHERE id = %s
                """,
                (
                    finished_at, games_updated, odds_saved, weather_saved,
                    model_res["new_bets_created"], model_res["bets_settled"], msg, run_id,
                ),
            )

        return {
            "run_id": run_id,
            "status": "success",
            "started_at": started_at,
            "finished_at": finished_at,
            "games_updated": games_updated,
            "odds_rows_saved": odds_saved,
            "weather_rows_saved": weather_saved,
            "new_bets_created": model_res["new_bets_created"],
            "bets_settled": model_res["bets_settled"],
            "new_bets": model_res["new_bets"],
            "email_alerts": email_res,
            "warnings": warnings,
        }

    except Exception as exc:
        finished_at = utc_now_iso()
        with db_session(conn_string) as (_, cur):
            cur.execute(
                f"UPDATE {sc}.scrape_runs SET finished_at = %s, status = 'error', message = %s WHERE id = %s",
                (finished_at, str(exc), run_id),
            )
        raise
