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
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
import re
import time
import traceback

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


def _parse_sbr_status(
    status_text: str | None,
    raw_status: str | None,
    ko_dt: datetime.datetime | None = None,
) -> str:
    st = str(status_text or "").strip().lower()
    rs = str(raw_status or "").strip()
    if "final" in st or st in ("f/ot", "completed") or rs == "3":
        return "final"
    if st in ("", "scheduled", "pre-game", "tbd") or rs in ("1", "6", "") or st.endswith(" et"):
        return "scheduled"
    if ko_dt is not None and ko_dt > datetime.datetime.now(datetime.timezone.utc):
        return "scheduled"
    return "in_progress"


def _extract_mi_total_books(odds_views: list[dict] | None) -> dict:
    mi_books = {}
    for ov in odds_views or []:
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
    return mi_books


def _fetch_sbr_matchup_odds(game_ids: list[int]) -> tuple[dict[int, dict], list[str]]:
    """
    Fallback fetcher for individual SBR matchup pages when SBR's weekly totals grid
    omits a week (e.g., holiday schedules) or drops games before kickoff.
    Fetches `/scores/nfl-football/matchup/{game_id}` concurrently to pull live
    `totalOddsViews` for all Michigan sportsbooks.
    """
    if not game_ids:
        return {}, []

    results = {}
    warnings = []
    sess = requests.Session()
    sess.headers.update(HEADERS)

    def _fetch_one(gid: int):
        url = f"https://www.sportsbookreview.com/scores/nfl-football/matchup/{gid}"
        r = sess.get(url, timeout=12)
        r.raise_for_status()
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text)
        if not m:
            return gid, None
        data = json.loads(m.group(1))
        mm = ((data.get("props", {}).get("pageProps") or {}).get("matchupModel") or {}).get("matchup") or {}
        gv = mm.get("gameView") or {}
        ov = mm.get("oddsViews") or {}
        tot_views = ov.get("totalOddsViews") or ov.get("totalsOddsViews") or []
        mi_books = _extract_mi_total_books(tot_views)

        ko_dt = parse_iso_utc(gv.get("startDate"))
        status = _parse_sbr_status(gv.get("gameStatusText"), gv.get("status"), ko_dt)
        a_score = gv.get("awayTeamScore")
        h_score = gv.get("homeTeamScore")

        return gid, {
            "mi_books": mi_books,
            "status": status if gv else None,
            "kickoff_utc": ko_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if ko_dt else None,
            "kickoff_ts": int(ko_dt.timestamp()) if ko_dt else None,
            "game_date": ko_dt.strftime("%Y-%m-%d") if ko_dt else None,
            "away_score": float(a_score) if status == "final" and a_score is not None else None,
            "home_score": float(h_score) if status == "final" and h_score is not None else None,
        }

    try:
        with ThreadPoolExecutor(max_workers=min(6, len(game_ids))) as pool:
            futs = {pool.submit(_fetch_one, int(gid)): int(gid) for gid in game_ids}
            for fut, gid in futs.items():
                try:
                    _, rec = fut.result()
                    if rec:
                        results[gid] = rec
                except Exception as exc:
                    warnings.append(f"SBR matchup {gid} fallback warning: {exc}")
    finally:
        sess.close()

    return results, warnings


def scrape_sbr_upcoming_and_recent(extra_weeks: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """
    Scrapes the current SBR NFL totals week plus previous week, next week, and any
    caller-supplied week labels (e.g. ESPN's current week if SBR jumped ahead).
    """
    warnings = []
    collected = {}  # game_id -> record

    try:
        curr_week_label, curr_rows = _fetch_sbr_totals_page(None)
    except Exception as e:
        return [], [f"SBR current week fetch failed: {e}"]

    pages_to_process = [(curr_week_label, curr_rows)]
    fetched_labels = {str(curr_week_label or "").strip().lower()}

    candidates = []
    w_num, gtype = _parse_week_num(curr_week_label)
    if w_num is not None and gtype == "REG":
        if w_num > 1:
            candidates.append(f"Week{w_num - 1}")
        if w_num < 18:
            candidates.append(f"Week{w_num + 1}")
        elif w_num == 18:
            candidates.append("WildCard")
    for ew in extra_weeks or []:
        if ew and ew not in candidates:
            candidates.append(ew)

    for cand in candidates:
        if cand.strip().lower() in fetched_labels:
            continue
        fetched_labels.add(cand.strip().lower())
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

            a_score = gv.get("awayTeamScore")
            h_score = gv.get("homeTeamScore")
            status = _parse_sbr_status(gv.get("gameStatusText"), gv.get("status"), ko_dt)
            mi_books = _extract_mi_total_books(gr.get("oddsViews"))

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


def _parse_espn_odds_num(val) -> float | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() == "EVEN":
        return 100.0 if s.upper() == "EVEN" else None
    try:
        num = float(s)
        return num if num != 0 else None
    except (TypeError, ValueError):
        return None


def _extract_espn_dk_total(competition: dict) -> dict | None:
    """
    Extracts DraftKings total line & over/under odds from an ESPN competition's
    `odds` block (used strictly as a last-resort fallback if SBR has zero books).
    """
    for od in competition.get("odds") or []:
        prov = str((od.get("provider") or {}).get("name") or "").strip().lower()
        if "draftkings" not in prov:
            continue
        tot = od.get("overUnder")
        if tot is None:
            continue
        try:
            total_line = float(tot)
        except (TypeError, ValueError):
            continue
        t_block = od.get("total") or {}
        over_odds = _parse_espn_odds_num(((t_block.get("over") or {}).get("close") or {}).get("odds"))
        under_odds = _parse_espn_odds_num(((t_block.get("under") or {}).get("close") or {}).get("odds"))
        if over_odds is None:
            over_odds = _parse_espn_odds_num(((t_block.get("over") or {}).get("open") or {}).get("odds"))
        if under_odds is None:
            under_odds = _parse_espn_odds_num(((t_block.get("under") or {}).get("open") or {}).get("odds"))
        return {
            "total_line": total_line,
            "over_odds": over_odds,
            "under_odds": under_odds,
        }
    return None


def fetch_espn_scoreboard_window(
    days_back: int = 5,
    days_ahead: int = 12,
    warnings: list[str] | None = None,
) -> dict:
    """
    Fetches ESPN NFL scoreboard events across the current week, previous 2 weeks,
    and next week using `seasontype` + `week` parameters (since ESPN rejects
    multi-day `dates=START-END` ranges with HTTP 400).
    Keyed by (away_team, home_team) with authoritative final scores, status,
    week numbers, venue names, and optional DraftKings fallback odds.
    """
    base_url = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
    espn_map = {}
    seen_keys = set()
    stype_map = {1: "PRE", 2: "REG", 3: "POST"}

    def _ingest_payload(data: dict):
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
                sc_val = comp.get("score")
                if comp.get("homeAway") == "away":
                    away_t, away_s = abbr, sc_val
                elif comp.get("homeAway") == "home":
                    home_t, home_s = abbr, sc_val

            if not away_t or not home_t:
                continue
            ko_ts = int(ko_dt.timestamp())
            dedup_key = (away_t, home_t, ko_ts)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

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
                "kickoff_ts": ko_ts,
                "away_score": a_num,
                "home_score": h_num,
                "status": status,
                "week": int(week_num) if week_num is not None else None,
                "game_type": gtype,
                "venue_name": venue_name,
                "dk_total": _extract_espn_dk_total(c),
            }
            espn_map.setdefault((away_t, home_t), []).append(rec)

    try:
        r = requests.get(base_url, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            if warnings is not None:
                warnings.append(f"ESPN default scoreboard HTTP {r.status_code}")
            return espn_map
        curr_data = r.json()
        _ingest_payload(curr_data)
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"ESPN default scoreboard warning: {exc}")
        return espn_map

    curr_season = curr_data.get("season") or {}
    curr_stype = curr_season.get("type")
    curr_week = (curr_data.get("week") or {}).get("number")

    extra_queries = []
    if curr_stype == 2 and isinstance(curr_week, int):
        for delta in (-2, -1, 1):
            w = curr_week + delta
            if 1 <= w <= 18:
                extra_queries.append((2, w))
        if curr_week >= 18:
            extra_queries.append((3, 1))
    elif curr_stype == 3 and isinstance(curr_week, int):
        if curr_week > 1:
            extra_queries.append((3, curr_week - 1))
        else:
            extra_queries.append((2, 18))
            extra_queries.append((2, 17))
        if curr_week < 5:
            extra_queries.append((3, curr_week + 1))
    elif curr_stype == 1 and isinstance(curr_week, int):
        if curr_week > 1:
            extra_queries.append((1, curr_week - 1))
        extra_queries.append((2, 1))

    for st_id, wk in extra_queries:
        try:
            rr = requests.get(
                f"{base_url}?seasontype={st_id}&week={wk}",
                headers=HEADERS,
                timeout=15,
            )
            if rr.status_code == 200:
                _ingest_payload(rr.json())
            elif warnings is not None:
                warnings.append(f"ESPN seasontype={st_id} week={wk} HTTP {rr.status_code}")
        except Exception as exc:
            if warnings is not None:
                warnings.append(f"ESPN seasontype={st_id} week={wk} warning: {exc}")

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
    run_id = None

    try:
        with db_session(conn_string) as (_, cur):
            cur.execute(
                f"INSERT INTO {sc}.scrape_runs (started_at, status) VALUES (%s, 'running') RETURNING id",
                (started_at,),
            )
            run_id = cur.fetchone()["id"]
        scrape_issues = []

        espn_warnings = []
        espn_map = fetch_espn_scoreboard_window(days_back=14, days_ahead=14, warnings=espn_warnings)
        for w in espn_warnings:
            scrape_issues.append({"category": "Games (ESPN)", "detail": w})

        # Also pass ESPN's active regular-season week(s) to SBR in case SBR's default landing week jumped ahead
        espn_extra_weeks = []
        for recs in espn_map.values():
            for rec in recs:
                if rec.get("game_type") == "REG" and rec.get("week") and rec.get("kickoff_ts", 0) >= now_ts - 4 * 86400:
                    lbl = f"Week{rec['week']}"
                    if lbl not in espn_extra_weeks:
                        espn_extra_weeks.append(lbl)

        sbr_games, warnings = scrape_sbr_upcoming_and_recent(extra_weeks=espn_extra_weeks)
        for w in warnings:
            scrape_issues.append({"category": "Games / Odds (SBR)", "detail": w})
        warnings.extend(espn_warnings)

        def _merge_espn_into_game(g: dict) -> dict | None:
            em = _match_espn(g, espn_map)
            if not em:
                return None
            if em["status"] == "final" and em["away_score"] is not None and em["home_score"] is not None:
                g["status"] = "final"
                g["away_score"] = em["away_score"]
                g["home_score"] = em["home_score"]
            elif em["status"] == "scheduled" and g.get("status") != "final":
                g["status"] = "scheduled"
            elif em["status"] == "in_progress" and g.get("status") == "scheduled":
                g["status"] = "in_progress"
            if em.get("week") is not None:
                g["week"] = em["week"]
            if em.get("game_type"):
                g["game_type"] = em["game_type"]
            if em.get("venue_name") and not g.get("stadium_id"):
                vinfo = resolve_venue(venue_name=em["venue_name"], home_team=g["home_team"])
                g.update(vinfo)
            return em

        for g in sbr_games:
            _merge_espn_into_game(g)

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
                (now_ts - 21 * 86400, now_ts + 14 * 86400),
            )
            db_pending_games = cur.fetchall()

        sbr_by_id = {g["game_id"]: g for g in sbr_games}
        espn_match_by_gid = {}
        for row in db_pending_games:
            gid = int(row["game_id"])
            if gid not in sbr_by_id:
                gdict = dict(row)
                gdict["mi_books"] = {}
                em = _merge_espn_into_game(gdict)
                if em:
                    espn_match_by_gid[gid] = em
                # Keep all upcoming/in-progress DB games (so weather & matchup-page odds stay fresh
                # even when SBR's weekly totals grid omits them) AND any recently completed finals.
                if gdict["status"] == "final" or gdict["kickoff_ts"] >= now_ts - 6 * 3600:
                    sbr_by_id[gid] = gdict

        # Fallback to individual SBR matchup pages for any upcoming game within 7 days missing MI odds
        # (games > 7 days out often do not have published SBR matchup pages yet and return HTTP 500)
        missing_odds_gids = [
            gid for gid, g in sbr_by_id.items()
            if g.get("status") != "final"
            and not g.get("mi_books")
            and 0 < (g["kickoff_ts"] - now_ts) <= 7 * 86400
        ]
        if missing_odds_gids:
            matchup_map, matchup_warnings = _fetch_sbr_matchup_odds(missing_odds_gids)
            warnings.extend(matchup_warnings)
            for w in matchup_warnings:
                scrape_issues.append({"category": "Odds (SBR Matchup)", "detail": w})
            for gid, mrec in matchup_map.items():
                g = sbr_by_id[gid]
                if mrec.get("mi_books"):
                    g["mi_books"] = mrec["mi_books"]
                if mrec.get("status") == "final" and mrec.get("away_score") is not None and mrec.get("home_score") is not None:
                    g["status"] = "final"
                    g["away_score"] = mrec["away_score"]
                    g["home_score"] = mrec["home_score"]
                if mrec.get("kickoff_ts") and mrec.get("kickoff_utc"):
                    g["kickoff_ts"] = mrec["kickoff_ts"]
                    g["kickoff_utc"] = mrec["kickoff_utc"]
                    if mrec.get("game_date"):
                        g["game_date"] = mrec["game_date"]

        # Last-resort fallback: if both SBR weekly grid and SBR matchup page returned 0 books
        # for a game within 7 days, use ESPN's DraftKings total line so a trigger window isn't blind.
        for gid, g in sbr_by_id.items():
            if (
                g.get("status") != "final"
                and not g.get("mi_books")
                and 0 < (g["kickoff_ts"] - now_ts) <= 7 * 86400
            ):
                em = espn_match_by_gid.get(gid) or _match_espn(g, espn_map)
                if em and em.get("dk_total"):
                    g["mi_books"] = {"draftkings": em["dk_total"]}
                    msg_fb = f"Used ESPN DraftKings fallback total for {g['away_team']}@{g['home_team']} ({gid}); SBR returned 0 MI books."
                    warnings.append(msg_fb)
                    scrape_issues.append({"category": "Odds (Fallback)", "detail": msg_fb})

        all_games = list(sbr_by_id.values())

        weather_by_gid = {}
        try:
            weather_by_gid = fetch_open_meteo_batched(all_games)
        except Exception as e:
            w_err = f"Open-Meteo weather fetch warning: {e}"
            warnings.append(w_err)
            scrape_issues.append({"category": "Weather (Open-Meteo)", "detail": w_err})

        # Silent-failure checks for upcoming outdoor games within the next 5 days (120h)
        # so missing odds or missing weather approaching 4d/2d trigger windows always alerts admin.
        for g in all_games:
            if g.get("indoor_outdoor") != "Outdoors" or g.get("status") == "final":
                continue
            hrs_out = round((g["kickoff_ts"] - now_ts) / 3600.0, 1)
            if not (0 < hrs_out <= 120.0):
                continue
            in_win = (FOUR_DAY_WINDOW[0] <= hrs_out <= FOUR_DAY_WINDOW[1]) or (
                TWO_DAY_WINDOW[0] <= hrs_out <= TWO_DAY_WINDOW[1]
            )
            win_tag = " [IN TRIGGER WINDOW]" if in_win else ""
            matchup_lbl = f"{g['away_team']}@{g['home_team']} ({g['game_id']}, {hrs_out}h out){win_tag}"

            if not g.get("mi_books"):
                msg_o = f"Missing MI sportsbook odds for outdoor game {matchup_lbl}."
                warnings.append(msg_o)
                scrape_issues.append({"category": "Odds (Missing)", "detail": msg_o})

            wentry_chk = weather_by_gid.get(g["game_id"]) or {}
            wdata_chk = wentry_chk.get("gfs_global") or wentry_chk.get("best_match")
            if not wdata_chk or any(
                wdata_chk.get(k) is None
                for k in ("mean_temp_f", "mean_wind_mph", "mean_rain_in", "mean_snow_in")
            ):
                msg_w = f"Missing or incomplete Open-Meteo weather forecast for outdoor game {matchup_lbl}."
                warnings.append(msg_w)
                scrape_issues.append({"category": "Weather (Missing)", "detail": msg_w})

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

        admin_alert_res = {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "no_issues"}
        if scrape_issues:
            from nfl_weather.notifier import send_scrape_error_alert
            admin_alert_res = send_scrape_error_alert(
                run_id=run_id,
                status="warning",
                issues=scrape_issues,
                stats_summary={
                    "games_updated": games_updated,
                    "odds_rows_saved": odds_saved,
                    "weather_rows_saved": weather_saved,
                },
                conn_string=conn_string,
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
            "admin_alert": admin_alert_res,
            "warnings": warnings,
        }

    except Exception as exc:
        finished_at = utc_now_iso()
        tb_tail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)[-4:]).strip()
        if run_id is not None:
            try:
                with db_session(conn_string) as (_, cur):
                    cur.execute(
                        f"UPDATE {sc}.scrape_runs SET finished_at = %s, status = 'error', message = %s WHERE id = %s",
                        (finished_at, str(exc), run_id),
                    )
            except Exception:
                pass
        try:
            from nfl_weather.notifier import send_scrape_error_alert
            send_scrape_error_alert(
                run_id=run_id,
                status="error",
                issues=[{"category": "Fatal Error", "detail": f"{type(exc).__name__}: {exc}\n{tb_tail}"}],
                stats_summary={},
                conn_string=conn_string,
            )
        except Exception:
            pass
        raise
