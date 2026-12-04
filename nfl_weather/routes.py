"""
Flask Blueprint for the NFL Weather Over/Under Betting API (PostgreSQL-backed).

Mounted at `/api/nfl-weather`:
  GET    /api/nfl-weather/health
  POST   /api/nfl-weather/scrape
  GET    /api/nfl-weather/bets
  GET    /api/nfl-weather/stats
  GET    /api/nfl-weather/scrape-runs
  POST   /api/nfl-weather/admin/verify
  POST   /api/nfl-weather/admin/scrape
  GET    /api/nfl-weather/admin/scrape-runs
  GET    /api/nfl-weather/admin/emails
  POST   /api/nfl-weather/admin/emails
  PATCH  /api/nfl-weather/admin/emails/<id>
  DELETE /api/nfl-weather/admin/emails/<id>
  GET    /api/nfl-weather/admin/email-status
  POST   /api/nfl-weather/admin/emails/test
"""
import datetime
import functools
import hmac
import os
import re
import threading

from flask import Blueprint, jsonify, request
import psycopg2

from nfl_weather.db import db_session, get_db_schema
from nfl_weather.model import compute_full_stats
from nfl_weather.notifier import get_resend_config, send_test_email
from nfl_weather.scraper import run_hourly_scrape
from nfl_weather.venues import sportsbook_display_name

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

nfl_weather_bp = Blueprint("nfl_weather", __name__, url_prefix="/api/nfl-weather")

_SCRAPE_LOCK = threading.Lock()


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_cron_auth() -> bool:
    expected = os.environ.get("CRON_API_KEY", "").strip()
    if not expected:
        return True
    provided = (
        request.headers.get("X-API-Key")
        or request.args.get("token")
        or ""
    ).strip()
    return hmac.compare_digest(provided, expected)


def _check_admin_password(provided: str | None) -> tuple[bool, int, str]:
    expected = os.environ.get("ADMIN_PASSWORD", "").strip()
    if not expected:
        return False, 503, "ADMIN_PASSWORD is not configured on the server."
    if not provided or not hmac.compare_digest(str(provided).strip(), expected):
        return False, 401, "Invalid admin password."
    return True, 200, "OK"


def require_admin(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        provided = request.headers.get("X-Admin-Password")
        ok, code, msg = _check_admin_password(provided)
        if not ok:
            return jsonify({"status": "error", "message": msg}), code
        return fn(*args, **kwargs)
    return wrapper


def _run_scrape_locked():
    if not _SCRAPE_LOCK.acquire(blocking=False):
        return jsonify({
            "status": "busy",
            "message": "A scrape job is already running. Try again shortly.",
        }), 409
    try:
        summary = run_hourly_scrape()
        return jsonify(summary), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        _SCRAPE_LOCK.release()


@nfl_weather_bp.route("/health", methods=["GET"])
def api_health():
    sc = get_db_schema()
    with db_session() as (_, cur):
        cur.execute(
            f"""
            SELECT
                (SELECT COUNT(*) FROM {sc}.games) AS games,
                (SELECT COUNT(*) FROM {sc}.games WHERE indoor_outdoor = 'Outdoors' AND status = 'final') AS completed_outdoor_games,
                (SELECT COUNT(*) FROM {sc}.odds_snapshots) AS odds_snapshots,
                (SELECT COUNT(*) FROM {sc}.weather_snapshots) AS weather_snapshots,
                (SELECT COUNT(*) FROM {sc}.bets) AS total_bets,
                (SELECT COUNT(*) FROM {sc}.bets WHERE status = 'pending') AS pending_bets
            """
        )
        counts = cur.fetchone()
        cur.execute(f"SELECT * FROM {sc}.scrape_runs ORDER BY id DESC LIMIT 1")
        last_scrape = cur.fetchone()

    return jsonify({
        "status": "ok",
        "database": "postgresql",
        "schema": sc,
        "counts": dict(counts),
        "last_scrape": dict(last_scrape) if last_scrape else None,
    })


@nfl_weather_bp.route("/scrape", methods=["POST"])
def api_scrape():
    """
    Hourly cron job endpoint:
      curl -s -X POST https://<host>/api/nfl-weather/scrape
    """
    if not _check_cron_auth():
        return jsonify({"status": "error", "message": "Unauthorized: invalid CRON_API_KEY"}), 401
    return _run_scrape_locked()


# ---------------- Admin Endpoints (Protected by ADMIN_PASSWORD) ----------------

@nfl_weather_bp.route("/admin/verify", methods=["POST"])
def api_admin_verify():
    body = request.get_json(silent=True) or {}
    provided = request.headers.get("X-Admin-Password") or body.get("password")
    ok, code, msg = _check_admin_password(provided)
    if not ok:
        return jsonify({"authenticated": False, "message": msg}), code
    return jsonify({"authenticated": True}), 200


@nfl_weather_bp.route("/admin/scrape", methods=["POST"])
@require_admin
def api_admin_scrape():
    return _run_scrape_locked()


@nfl_weather_bp.route("/admin/scrape-runs", methods=["GET"])
@require_admin
def api_admin_scrape_runs():
    sc = get_db_schema()
    limit = min(int(request.args.get("limit", 30)), 200)
    with db_session() as (_, cur):
        cur.execute(
            f"SELECT * FROM {sc}.scrape_runs ORDER BY id DESC LIMIT %s",
            (limit,),
        )
        rows = cur.fetchall()
    return jsonify({"runs": [dict(r) for r in rows]})


@nfl_weather_bp.route("/admin/emails", methods=["GET"])
@require_admin
def api_admin_emails_list():
    sc = get_db_schema()
    with db_session() as (_, cur):
        cur.execute(f"SELECT * FROM {sc}.email_subscribers ORDER BY id DESC")
        rows = cur.fetchall()
    return jsonify({"subscribers": [dict(r) for r in rows]})


@nfl_weather_bp.route("/admin/emails", methods=["POST"])
@require_admin
def api_admin_emails_create():
    sc = get_db_schema()
    body = request.get_json(silent=True) or {}
    email = str(body.get("email") or "").strip().lower()
    name = str(body.get("name") or "").strip()
    notify_4d = 1 if body.get("notify_4d", True) else 0
    notify_2d = 1 if body.get("notify_2d", True) else 0
    active = 1 if body.get("active", True) else 0

    if not email or not EMAIL_RE.match(email):
        return jsonify({"status": "error", "message": "Please enter a valid email address."}), 400

    try:
        with db_session() as (_, cur):
            cur.execute(
                f"""
                INSERT INTO {sc}.email_subscribers (email, name, notify_4d, notify_2d, active, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (email, name, notify_4d, notify_2d, active, _utc_now_iso()),
            )
            row = cur.fetchone()
        return jsonify({"subscriber": dict(row)}), 201
    except psycopg2.IntegrityError:
        return jsonify({"status": "error", "message": f"{email} is already on the email list."}), 409


@nfl_weather_bp.route("/admin/emails/<int:sub_id>", methods=["PATCH"])
@require_admin
def api_admin_emails_update(sub_id: int):
    sc = get_db_schema()
    body = request.get_json(silent=True) or {}
    fields = []
    params = []

    if "name" in body:
        fields.append("name = %s")
        params.append(str(body["name"] or "").strip())
    if "notify_4d" in body:
        fields.append("notify_4d = %s")
        params.append(1 if body["notify_4d"] else 0)
    if "notify_2d" in body:
        fields.append("notify_2d = %s")
        params.append(1 if body["notify_2d"] else 0)
    if "active" in body:
        fields.append("active = %s")
        params.append(1 if body["active"] else 0)

    if not fields:
        return jsonify({"status": "error", "message": "No valid fields to update."}), 400

    with db_session() as (_, cur):
        cur.execute(
            f"UPDATE {sc}.email_subscribers SET {', '.join(fields)} WHERE id = %s RETURNING *",
            params + [sub_id],
        )
        row = cur.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Subscriber not found."}), 404
    return jsonify({"subscriber": dict(row)}), 200


@nfl_weather_bp.route("/admin/emails/<int:sub_id>", methods=["DELETE"])
@require_admin
def api_admin_emails_delete(sub_id: int):
    sc = get_db_schema()
    with db_session() as (_, cur):
        cur.execute(f"DELETE FROM {sc}.email_subscribers WHERE id = %s", (sub_id,))
        if cur.rowcount == 0:
            return jsonify({"status": "error", "message": "Subscriber not found."}), 404
    return jsonify({"deleted": sub_id}), 200


@nfl_weather_bp.route("/admin/email-status", methods=["GET"])
@require_admin
def api_admin_email_status():
    sc = get_db_schema()
    cfg = get_resend_config()
    with db_session() as (_, cur):
        cur.execute(f"SELECT * FROM {sc}.email_logs ORDER BY id DESC LIMIT 25")
        logs = [dict(r) for r in cur.fetchall()]
    return jsonify({
        "configured": cfg["configured"],
        "from_email": cfg["from_email"],
        "app_url": cfg["app_url"],
        "logs": logs,
    }), 200


@nfl_weather_bp.route("/admin/emails/test", methods=["POST"])
@require_admin
def api_admin_emails_test():
    body = request.get_json(silent=True) or {}
    target = body.get("email")
    try:
        res = send_test_email(target_email=target)
        status_code = 200 if res["sent"] > 0 and res["failed"] == 0 else 502
        return jsonify(res), status_code
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400


@nfl_weather_bp.route("/bets", methods=["GET"])
def api_bets():
    """
    Returns recommended & historical bets sorted MOST RECENT FIRST:
    pending upcoming bets appear first, followed by settled bets ordered by kickoff_ts DESC.
    """
    sc = get_db_schema()
    strategy = request.args.get("strategy", "all").strip()
    status = request.args.get("status", "all").strip()
    source = request.args.get("source", "all").strip()
    side = request.args.get("side", "all").strip()
    search = request.args.get("search", "").strip().upper()
    limit = min(int(request.args.get("limit", 200)), 2000)
    offset = max(int(request.args.get("offset", 0)), 0)

    where = ["1=1"]
    params = []

    if strategy in ("4d_under_0.5", "2d_both_0.5"):
        where.append("b.strategy = %s")
        params.append(strategy)

    if status == "pending":
        where.append("b.status = 'pending'")
    elif status == "settled":
        where.append("b.status IN ('won', 'lost', 'push')")
    elif status in ("won", "lost", "push"):
        where.append("b.status = %s")
        params.append(status)

    if source == "live":
        where.append("b.is_historical_cv = 0")
    elif source == "historical":
        where.append("b.is_historical_cv = 1")

    if side in ("Over", "Under"):
        where.append("b.side = %s")
        params.append(side)

    if search:
        where.append(
            "(UPPER(g.away_team) LIKE %s OR UPPER(g.home_team) LIKE %s "
            "OR UPPER(COALESCE(g.venue_name, '')) LIKE %s OR UPPER(b.sportsbook) LIKE %s)"
        )
        like_q = f"%{search}%"
        params.extend([like_q, like_q, like_q, like_q])

    where_sql = " AND ".join(where)

    with db_session() as (_, cur):
        cur.execute(
            f"SELECT COUNT(*) AS cnt FROM {sc}.bets b JOIN {sc}.games g ON g.game_id = b.game_id WHERE {where_sql}",
            params,
        )
        total_count = cur.fetchone()["cnt"]

        cur.execute(
            f"""
            SELECT
                b.*,
                g.season, g.week, g.game_type, g.game_date, g.kickoff_utc, g.kickoff_ts,
                g.away_team, g.home_team, g.away_score, g.home_score, g.total_score,
                g.venue_name, g.roof_type, g.status AS game_status
            FROM {sc}.bets b
            JOIN {sc}.games g ON g.game_id = b.game_id
            WHERE {where_sql}
            ORDER BY
                CASE WHEN b.status = 'pending' THEN 0 ELSE 1 END ASC,
                g.kickoff_ts DESC,
                b.created_at DESC,
                b.id DESC
            LIMIT %s OFFSET %s
            """,
            params + [limit, offset],
        )
        rows = cur.fetchall()

    bets = []
    for r in rows:
        d = dict(r)
        d["sportsbook_name"] = sportsbook_display_name(d["sportsbook"])
        d["strategy_label"] = "4d 0.5 Under" if d["strategy"] == "4d_under_0.5" else "2d 0.5 O/U"
        d["matchup"] = f"{d['away_team']} @ {d['home_team']}"
        bets.append(d)

    return jsonify({
        "total": total_count,
        "limit": limit,
        "offset": offset,
        "bets": bets,
    })


@nfl_weather_bp.route("/stats", methods=["GET"])
def api_stats():
    try:
        bankroll = float(request.args.get("bankroll", 5000))
        bankroll = max(500.0, min(bankroll, 250000.0))
    except (TypeError, ValueError):
        bankroll = 5000.0

    try:
        unit_stake = float(request.args.get("unit", 100))
        unit_stake = max(10.0, min(unit_stake, 10000.0))
    except (TypeError, ValueError):
        unit_stake = 100.0

    data = compute_full_stats(custom_bankroll=bankroll, unit_stake=unit_stake)
    return jsonify(data)


@nfl_weather_bp.route("/scrape-runs", methods=["GET"])
@require_admin
def api_scrape_runs():
    sc = get_db_schema()
    limit = min(int(request.args.get("limit", 30)), 200)
    with db_session() as (_, cur):
        cur.execute(
            f"SELECT * FROM {sc}.scrape_runs ORDER BY id DESC LIMIT %s",
            (limit,),
        )
        rows = cur.fetchall()
    return jsonify({"runs": [dict(r) for r in rows]})
