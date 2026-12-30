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
import html
import os
import re
import secrets
import threading

from flask import Blueprint, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import psycopg2

from nfl_weather.db import db_session, get_db_schema
from nfl_weather.model import (
    V1_STRATEGIES,
    V2_STRATEGIES,
    compute_full_stats,
    strategy_display_label,
)
from nfl_weather.notifier import get_resend_config, send_test_email
from nfl_weather.scraper import run_hourly_scrape
from nfl_weather.venues import sportsbook_display_name

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

nfl_weather_bp = Blueprint("nfl_weather", __name__, url_prefix="/api/nfl-weather")

_SCRAPE_LOCK = threading.Lock()


def _client_ip() -> str:
    """Resolve client IP behind Cloudflare / reverse proxy for rate limiting."""
    cf_ip = (request.headers.get("CF-Connecting-IP") or "").strip()
    if cf_ip:
        return cf_ip
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return get_remote_address() or "127.0.0.1"


nfl_weather_limiter = Limiter(
    key_func=_client_ip,
    storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
)


@nfl_weather_bp.errorhandler(429)
def _handle_rate_limit(exc):
    return jsonify({
        "status": "error",
        "message": "Too many subscribe requests. Please wait a minute and try again.",
    }), 429


def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return email or ""
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "*"
    else:
        masked_local = local[0] + "*" * min(len(local) - 2, 5) + local[-1]
    return f"{masked_local}@{domain}"


def _render_unsubscribe_html(title: str, message: str, app_url: str, ok: bool = True) -> str:
    accent = "#22c55e" if ok else "#f87171"
    badge_bg = "rgba(34, 197, 94, 0.15)" if ok else "rgba(248, 113, 113, 0.15)"
    badge_txt = "UNSUBSCRIBED" if ok else "LINK INVALID"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} — NFL Weather O/U Edge</title>
</head>
<body style="margin:0;padding:24px;min-height:100vh;box-sizing:border-box;display:flex;align-items:center;justify-content:center;background:#0b1120;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#f1f5f9;">
  <div style="max-width:480px;width:100%;background:#151f33;border:1px solid #24324d;border-radius:12px;padding:28px 26px;text-align:center;">
    <div style="display:inline-block;padding:4px 10px;border-radius:999px;background:{badge_bg};color:{accent};font-size:11px;font-weight:700;letter-spacing:0.06em;margin-bottom:14px;">
      {badge_txt}
    </div>
    <h1 style="margin:0 0 10px;font-size:21px;color:#f8fafc;">{html.escape(title)}</h1>
    <p style="margin:0 0 22px;font-size:14px;line-height:1.55;color:#94a3b8;">{html.escape(message)}</p>
    <a href="{html.escape(app_url)}" style="display:inline-block;padding:10px 18px;background:linear-gradient(135deg,#0284c7,#2563eb);color:#ffffff;text-decoration:none;border-radius:8px;font-weight:600;font-size:14px;">
      Back to NFL Weather Dashboard
    </a>
  </div>
</body>
</html>"""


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
                (SELECT COUNT(*) FROM {sc}.games WHERE indoor_outdoor = 'Outdoors' AND status = 'final' AND COALESCE(game_type, 'REG') != 'PRE') AS completed_outdoor_games,
                (SELECT COUNT(*) FROM {sc}.odds_snapshots) AS odds_snapshots,
                (SELECT COUNT(*) FROM {sc}.weather_snapshots) AS weather_snapshots,
                (SELECT COUNT(*) FROM {sc}.bets WHERE model_version = 'v2') AS total_bets,
                (SELECT COUNT(*) FROM {sc}.bets WHERE model_version = 'v2' AND status = 'pending') AS pending_bets
            """
        )
        counts = cur.fetchone()
        cur.execute(f"SELECT * FROM {sc}.scrape_runs ORDER BY id DESC LIMIT 1")
        last_scrape = cur.fetchone()

    return jsonify({
        "status": "ok",
        "model_version": "v2",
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


# ---------------- Public Subscribe / Unsubscribe Endpoints ----------------

@nfl_weather_bp.route("/subscribe", methods=["POST"])
@nfl_weather_limiter.limit("5 per minute")
def api_public_subscribe():
    """
    Public self-service signup for NFL Weather email alerts.
    Rate-limited to 5 requests per minute per client IP.
    """
    sc = get_db_schema()
    body = request.get_json(silent=True) or {}
    email = str(body.get("email") or "").strip().lower()
    name = str(body.get("name") or "").strip()[:100]
    notify_4d = 1 if body.get("notify_4d", True) else 0
    notify_2d = 1 if body.get("notify_2d", True) else 0

    if not email or len(email) > 254 or not EMAIL_RE.match(email):
        return jsonify({"status": "error", "message": "Please enter a valid email address."}), 400
    if not notify_4d and not notify_2d:
        return jsonify({"status": "error", "message": "Select at least one alert strategy (4d Unders or 2d Unders)."}), 400

    now_iso = _utc_now_iso()
    with db_session() as (_, cur):
        cur.execute(
            f"SELECT id, active, unsubscribed, unsubscribe_token FROM {sc}.email_subscribers WHERE email = %s",
            (email,),
        )
        existing = cur.fetchone()
        if existing:
            token = existing["unsubscribe_token"] or secrets.token_urlsafe(32)
            was_inactive = bool(existing["unsubscribed"]) or not bool(existing["active"])
            if name:
                cur.execute(
                    f"""
                    UPDATE {sc}.email_subscribers
                    SET name = %s, notify_4d = %s, notify_2d = %s,
                        active = 1, unsubscribed = 0, unsubscribed_at = NULL,
                        unsubscribe_token = %s
                    WHERE id = %s
                    """,
                    (name, notify_4d, notify_2d, token, existing["id"]),
                )
            else:
                cur.execute(
                    f"""
                    UPDATE {sc}.email_subscribers
                    SET notify_4d = %s, notify_2d = %s,
                        active = 1, unsubscribed = 0, unsubscribed_at = NULL,
                        unsubscribe_token = %s
                    WHERE id = %s
                    """,
                    (notify_4d, notify_2d, token, existing["id"]),
                )
            if was_inactive:
                return jsonify({
                    "status": "resubscribed",
                    "message": "Welcome back! Your email alerts have been re-enabled.",
                }), 200
            return jsonify({
                "status": "updated",
                "message": "You're already subscribed — your alert preferences have been updated.",
            }), 200

        token = secrets.token_urlsafe(32)
        cur.execute(
            f"""
            INSERT INTO {sc}.email_subscribers (
                email, name, notify_4d, notify_2d, active,
                unsubscribed, unsubscribed_at, unsubscribe_token, created_at
            )
            VALUES (%s, %s, %s, %s, 1, 0, NULL, %s, %s)
            """,
            (email, name, notify_4d, notify_2d, token, now_iso),
        )
    return jsonify({
        "status": "subscribed",
        "message": "Subscribed! You'll receive an email whenever new plays trigger.",
    }), 201


@nfl_weather_bp.route("/unsubscribe", methods=["GET", "POST"])
def api_public_unsubscribe():
    """
    Unsubscribes a user by their unique unsubscribe_token without deleting their
    database record (flags `unsubscribed = 1`, `active = 0`, and records `unsubscribed_at`).
    Supports both direct email-link GET clicks (HTML response) and JSON/RFC-8058 POST calls.
    """
    sc = get_db_schema()
    body = request.get_json(silent=True) or {}
    token = (
        request.args.get("token")
        or body.get("token")
        or request.form.get("token")
        or ""
    ).strip()

    wants_json = (
        request.method == "POST"
        or request.is_json
        or (
            request.accept_mimetypes.accept_json
            and not request.accept_mimetypes.accept_html
        )
    )
    app_url = get_resend_config()["app_url"]

    if not token:
        if wants_json:
            return jsonify({"status": "error", "message": "Missing unsubscribe token."}), 400
        return _render_unsubscribe_html(
            "Missing Unsubscribe Link",
            "This unsubscribe link is incomplete. Use the unsubscribe link at the bottom of your alert email.",
            app_url,
            ok=False,
        ), 400

    with db_session() as (_, cur):
        cur.execute(
            f"SELECT id, email, unsubscribed FROM {sc}.email_subscribers WHERE unsubscribe_token = %s",
            (token,),
        )
        row = cur.fetchone()
        if not row:
            if wants_json:
                return jsonify({"status": "error", "message": "Invalid or expired unsubscribe link."}), 404
            return _render_unsubscribe_html(
                "Invalid Unsubscribe Link",
                "We couldn't find a matching subscription for this link.",
                app_url,
                ok=False,
            ), 404

        if not row["unsubscribed"]:
            cur.execute(
                f"""
                UPDATE {sc}.email_subscribers
                SET unsubscribed = 1, active = 0, unsubscribed_at = %s
                WHERE id = %s
                """,
                (_utc_now_iso(), row["id"]),
            )
        else:
            cur.execute(
                f"UPDATE {sc}.email_subscribers SET active = 0 WHERE id = %s",
                (row["id"],),
            )

    masked = _mask_email(row["email"])
    if wants_json:
        return jsonify({
            "status": "unsubscribed",
            "email": masked,
            "message": f"{masked} has been unsubscribed from NFL Weather O/U email alerts.",
        }), 200

    return _render_unsubscribe_html(
        "You've Been Unsubscribed",
        f"{masked} will no longer receive NFL Weather O/U bet alerts. You can re-subscribe anytime from the dashboard.",
        app_url,
        ok=True,
    ), 200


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
                INSERT INTO {sc}.email_subscribers (
                    email, name, notify_4d, notify_2d, active,
                    unsubscribed, unsubscribed_at, unsubscribe_token, created_at
                )
                VALUES (%s, %s, %s, %s, %s, 0, NULL, %s, %s)
                RETURNING *
                """,
                (email, name, notify_4d, notify_2d, active, secrets.token_urlsafe(32), _utc_now_iso()),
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
    if "unsubscribed" in body:
        is_unsub = 1 if body["unsubscribed"] else 0
        fields.append("unsubscribed = %s")
        params.append(is_unsub)
        if is_unsub:
            fields.append("active = 0")
            fields.append("unsubscribed_at = %s")
            params.append(_utc_now_iso())
        else:
            fields.append("unsubscribed_at = NULL")
    if "active" in body:
        is_active = 1 if body["active"] else 0
        fields.append("active = %s")
        params.append(is_active)
        if is_active and "unsubscribed" not in body:
            fields.append("unsubscribed = 0")
            fields.append("unsubscribed_at = NULL")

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


def _query_bets_payload(model_version: str = "v2"):
    """
    Shared query helper returning paginated bets strictly for `model_version` ('v2' or 'v1').
    """
    sc = get_db_schema()
    mv = "v1" if str(model_version).lower() == "v1" else "v2"
    allowed_strategies = V1_STRATEGIES if mv == "v1" else V2_STRATEGIES

    strategy = request.args.get("strategy", "all").strip()
    status = request.args.get("status", "all").strip()
    source = request.args.get("source", "all").strip()
    side = request.args.get("side", "all").strip()
    search = request.args.get("search", "").strip().upper()
    limit = min(int(request.args.get("limit", 200)), 2000)
    offset = max(int(request.args.get("offset", 0)), 0)

    where = ["b.model_version = %s"]
    params = [mv]

    if strategy in allowed_strategies:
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
        d["strategy_label"] = strategy_display_label(d["strategy"])
        d["matchup"] = f"{d['away_team']} @ {d['home_team']}"
        bets.append(d)

    return jsonify({
        "model_version": mv,
        "total": total_count,
        "limit": limit,
        "offset": offset,
        "bets": bets,
    })


def _parse_ror_query_args() -> tuple[float, float]:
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

    return bankroll, unit_stake


@nfl_weather_bp.route("/bets", methods=["GET"])
def api_bets():
    """Public V2 recommended & historical bets sorted MOST RECENT FIRST."""
    return _query_bets_payload(model_version="v2")


@nfl_weather_bp.route("/stats", methods=["GET"])
def api_stats():
    """Public V2 model fit, bet performance, Risk of Ruin, and upcoming watchlist."""
    bankroll, unit_stake = _parse_ror_query_args()
    data = compute_full_stats(custom_bankroll=bankroll, unit_stake=unit_stake, model_version="v2")
    return jsonify(data)


@nfl_weather_bp.route("/admin/v1/bets", methods=["GET"])
@require_admin
def api_admin_v1_bets():
    """Admin-only legacy V1 recommended & historical bets."""
    return _query_bets_payload(model_version="v1")


@nfl_weather_bp.route("/admin/v1/stats", methods=["GET"])
@require_admin
def api_admin_v1_stats():
    """Admin-only legacy V1 model fit, bet performance, Risk of Ruin, and upcoming watchlist."""
    bankroll, unit_stake = _parse_ror_query_args()
    data = compute_full_stats(custom_bankroll=bankroll, unit_stake=unit_stake, model_version="v1")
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
