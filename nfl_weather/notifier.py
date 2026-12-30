"""
Resend email notification service for NFL Weather O/U bet triggers.

Condenses multiple newly triggered bets from a single scrape run into ONE
clean HTML + plain-text email per active subscriber (respecting each subscriber's
notify_4d / notify_2d flags) and logs every send attempt to PostgreSQL `nfl_weather.email_logs`.
"""
import datetime
import html
import os
import secrets
import time
from urllib.parse import quote, urlsplit

from dotenv import load_dotenv
import requests

from nfl_weather.db import db_session, get_db_schema

RESEND_API_URL = "https://api.resend.com/emails"


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_resend_config() -> dict:
    load_dotenv()
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    from_email = os.environ.get(
        "RESEND_FROM_EMAIL", "NFL Weather Alerts <onboarding@resend.dev>"
    ).strip()
    app_url = os.environ.get("APP_PUBLIC_URL", "http://localhost:5000/#/nfl-weather").strip().rstrip("/")
    admin_email_raw = os.environ.get("ADMIN_EMAIL", "").strip()
    admin_emails = [e.strip() for e in admin_email_raw.split(",") if e.strip()]
    return {
        "configured": bool(api_key),
        "api_key": api_key,
        "from_email": from_email,
        "app_url": app_url,
        "admin_email": admin_email_raw,
        "admin_emails": admin_emails,
    }


def _fmt_odds(odds) -> str:
    if odds is None:
        return "—"
    n = int(round(float(odds)))
    return f"+{n}" if n > 0 else f"{n}"


def _fmt_weather(b: dict) -> str:
    parts = []
    if b.get("pred_wind_mph") is not None:
        parts.append(f"{float(b['pred_wind_mph']):.1f} mph wind")
    if b.get("pred_rain_in") and float(b["pred_rain_in"]) > 0:
        parts.append(f"{float(b['pred_rain_in']):.3f}\" rain")
    if b.get("pred_snow_in") and float(b["pred_snow_in"]) > 0:
        parts.append(f"{float(b['pred_snow_in']):.3f}\" snow")
    if b.get("pred_temp_f") is not None:
        parts.append(f"{round(float(b['pred_temp_f']))}°F")
    return " · ".join(parts) if parts else "—"


def _strategy_label(strat: str) -> str:
    labels = {
        "v2_4d_under": "4d Under (V2)",
        "v2_2d_under": "2d Under (V2)",
        "4d_under_0.5": "4d 0.5 Under (V1)",
        "2d_both_0.5": "2d 0.5 O/U (V1)",
    }
    return labels.get(str(strat), str(strat))


def get_base_origin(app_url: str) -> str:
    parsed = urlsplit(app_url)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return app_url.rstrip("/")


def build_unsubscribe_url(token: str | None, app_url: str) -> str | None:
    if not token:
        return None
    origin = get_base_origin(app_url)
    return f"{origin}/api/nfl-weather/unsubscribe?token={quote(str(token), safe='')}"


def build_digest_email(
    bets: list[dict],
    app_url: str,
    is_test: bool = False,
    unsubscribe_url: str | None = None,
) -> tuple[str, str, str]:
    """
    Returns (subject, html_body, text_body) condensing 1..N triggered bets into a single email.
    """
    prefix = "[TEST] " if is_test else ""
    if len(bets) == 1:
        b = bets[0]
        subject = (
            f"{prefix}[NFL Weather Bet] {b['side'].upper()} {b['line']} "
            f"— {b['matchup']} ({b['sportsbook']} {_fmt_odds(b['american_odds'])})"
        )
    else:
        matchups = ", ".join(b["matchup"] for b in bets[:3])
        extra = f" +{len(bets) - 3} more" if len(bets) > 3 else ""
        subject = f"{prefix}[NFL Weather Bets] {len(bets)} New Triggers ({matchups}{extra})"

    text_lines = [
        f"{'TEST ' if is_test else ''}NFL Weather O/U — {len(bets)} New Bet Trigger{'s' if len(bets) != 1 else ''}",
        "=" * 60,
        "",
    ]
    for i, b in enumerate(bets, 1):
        strat_lbl = _strategy_label(b["strategy"])
        dev = float(b["predicted_deviation"])
        ev_note = f" | EV: {float(b['ev_pct']):+.1f}%" if b.get("ev_pct") is not None else ""
        text_lines.append(
            f"{i}. {b['matchup']} ({b.get('venue_name') or 'Outdoor'}) — Kickoff: {b['kickoff_utc']}\n"
            f"   Play:     {b['side'].upper()} {b['line']} ({_fmt_odds(b['american_odds'])}) @ {b['sportsbook']}\n"
            f"   Strategy: {strat_lbl} | Model Edge: {dev:+.2f} pts{ev_note} | Stake: ${float(b.get('stake', 100)):.0f}\n"
            f"   Weather:  {_fmt_weather(b)}\n"
        )
    text_lines.append(f"Dashboard: {app_url}")
    if unsubscribe_url:
        text_lines.append(f"Unsubscribe: {unsubscribe_url}")
    text_body = "\n".join(text_lines)

    rows_html = []
    for b in bets:
        side = str(b["side"]).upper()
        side_bg = "#0ea5e9" if side == "UNDER" else "#f59e0b"
        strat_lbl = html.escape(_strategy_label(b["strategy"]))
        matchup = html.escape(str(b["matchup"]))
        venue = html.escape(str(b.get("venue_name") or "Outdoor Stadium"))
        kickoff = html.escape(str(b.get("kickoff_utc") or ""))
        book = html.escape(str(b.get("sportsbook") or ""))
        line_str = f"{float(b['line']):.1f}"
        odds_str = html.escape(_fmt_odds(b.get("american_odds")))
        dev_str = f"{float(b['predicted_deviation']):+.2f} pts"
        ev_sub = (
            f"EV: {float(b['ev_pct']):+.1f}% &middot; "
            if b.get("ev_pct") is not None else ""
        )
        weather_str = html.escape(_fmt_weather(b))
        stake_str = f"${float(b.get('stake', 100)):.0f}"

        rows_html.append(
            f"""
            <tr>
              <td style="padding:12px 10px;border-bottom:1px solid #1e293b;">
                <div style="font-weight:700;color:#f8fafc;font-size:14px;">{matchup}</div>
                <div style="color:#94a3b8;font-size:12px;margin-top:2px;">{venue} &middot; {kickoff}</div>
                <div style="color:#cbd5e1;font-size:12px;margin-top:4px;">{weather_str}</div>
              </td>
              <td style="padding:12px 10px;border-bottom:1px solid #1e293b;white-space:nowrap;">
                <span style="display:inline-block;padding:3px 8px;border-radius:999px;background:{side_bg};color:#0b1120;font-weight:700;font-size:11px;">
                  {side} {line_str}
                </span>
                <div style="color:#94a3b8;font-size:11px;margin-top:4px;">{strat_lbl}</div>
              </td>
              <td style="padding:12px 10px;border-bottom:1px solid #1e293b;white-space:nowrap;">
                <div style="font-weight:700;color:#f8fafc;font-size:13px;">{book}</div>
                <div style="color:#38bdf8;font-size:12px;">Odds: {odds_str}</div>
              </td>
              <td style="padding:12px 10px;border-bottom:1px solid #1e293b;text-align:right;white-space:nowrap;">
                <div style="font-weight:700;color:#4ade80;font-size:13px;">{dev_str}</div>
                <div style="color:#94a3b8;font-size:11px;">{ev_sub}Stake: {stake_str}</div>
              </td>
            </tr>
            """
        )

    banner = (
        '<div style="background:#78350f;color:#fef3c7;padding:8px 12px;border-radius:6px;'
        'font-size:12px;margin-bottom:14px;"><strong>TEST ALERT:</strong> Sample condensed digest verifying Resend delivery.</div>'
        if is_test else ""
    )

    unsub_footer_html = (
        f' &middot; <a href="{html.escape(unsubscribe_url)}" style="color:#94a3b8;text-decoration:underline;">Unsubscribe</a>'
        if unsubscribe_url else ""
    )

    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:20px;background:#0b1120;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <div style="max-width:680px;margin:0 auto;background:#111827;border:1px solid #24324d;border-radius:12px;padding:22px;">
    {banner}
    <h2 style="margin:0 0 6px;color:#f8fafc;font-size:19px;">
      NFL Weather O/U — {len(bets)} New Bet Trigger{'s' if len(bets) != 1 else ''}
    </h2>
    <p style="margin:0 0 16px;color:#94a3b8;font-size:13px;">
      Triggered by the V2 weather model at the single-shot 96h (4d) / 48h (2d) evaluation mark using the highest-EV Michigan sportsbook line.
    </p>
    <table style="width:100%;border-collapse:collapse;background:#0f172a;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">
      <thead>
        <tr style="background:#151f33;color:#94a3b8;font-size:11px;text-transform:uppercase;letter-spacing:0.05em;">
          <th style="padding:9px 10px;text-align:left;">Game &amp; Forecast</th>
          <th style="padding:9px 10px;text-align:left;">Play</th>
          <th style="padding:9px 10px;text-align:left;">Best Book</th>
          <th style="padding:9px 10px;text-align:right;">Model Edge</th>
        </tr>
      </thead>
      <tbody>
        {"".join(rows_html)}
      </tbody>
    </table>
    <div style="margin-top:18px;display:flex;justify-content:space-between;align-items:center;">
      <a href="{html.escape(app_url)}" style="display:inline-block;padding:9px 16px;background:#2563eb;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:600;font-size:13px;">
        Open Dashboard &rarr;
      </a>
    </div>
    <p style="margin:16px 0 0;color:#64748b;font-size:11px;">
      Sent automatically by NFL Weather O/U Edge.{unsub_footer_html}
    </p>
  </div>
</body>
</html>"""

    return subject, html_body, text_body


def _send_via_resend(
    api_key: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    unsubscribe_url: str | None = None,
) -> tuple[bool, str | None, str | None]:
    try:
        payload = {
            "from": from_email,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
        if unsubscribe_url:
            payload["headers"] = {
                "List-Unsubscribe": f"<{unsubscribe_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            }
        r = requests.post(
            RESEND_API_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=15,
        )
        data = {}
        try:
            data = r.json()
        except Exception:
            pass
        if 200 <= r.status_code < 300:
            return True, str(data.get("id") or ""), None
        err = data.get("message") or data.get("error") or f"HTTP {r.status_code}: {r.text[:200]}"
        return False, None, str(err)
    except Exception as exc:
        return False, None, str(exc)


def _log_email_attempt(cur, recipient: str, subject: str, bet_count: int, ok: bool, provider_id: str | None, error: str | None, schema: str | None = None):
    sc = schema or get_db_schema()
    cur.execute(
        f"""
        INSERT INTO {sc}.email_logs (sent_at, recipient, subject, bet_count, status, provider_id, error)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (_utc_now_iso(), recipient, subject, bet_count, "sent" if ok else "failed", provider_id, error),
    )


def send_bet_trigger_alerts(new_bets: list[dict], conn_string: str | None = None) -> dict:
    """
    Condenses newly triggered V2 bets into ONE email per active subscriber matching their
    strategy preferences (notify_4d / notify_2d) and sends via Resend.
    Legacy V1 triggers are strictly excluded from email notifications.
    """
    v2_bets = [
        b for b in (new_bets or [])
        if b.get("model_version", "v2") == "v2"
        and b.get("strategy") in ("v2_4d_under", "v2_2d_under")
    ]
    if not v2_bets:
        return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "no_new_v2_bets"}

    cfg = get_resend_config()
    if not cfg["configured"]:
        return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "RESEND_API_KEY not configured"}

    sc = get_db_schema()
    with db_session(conn_string) as (_, cur):
        cur.execute(
            f"""
            SELECT id, email, name, notify_4d, notify_2d, unsubscribe_token
            FROM {sc}.email_subscribers
            WHERE active = 1 AND COALESCE(unsubscribed, 0) = 0
            ORDER BY id ASC
            """
        )
        subs = [dict(r) for r in cur.fetchall()]
        for sub in subs:
            if not sub.get("unsubscribe_token"):
                tok = secrets.token_urlsafe(32)
                cur.execute(
                    f"UPDATE {sc}.email_subscribers SET unsubscribe_token = %s WHERE id = %s",
                    (tok, sub["id"]),
                )
                sub["unsubscribe_token"] = tok

    if not subs:
        return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "no_active_subscribers"}

    attempted = sent = failed = 0
    errors = []

    for idx, sub in enumerate(subs):
        matching = [
            b for b in v2_bets
            if (b["strategy"] == "v2_4d_under" and sub["notify_4d"])
            or (b["strategy"] == "v2_2d_under" and sub["notify_2d"])
        ]
        if not matching:
            continue

        unsub_url = build_unsubscribe_url(sub.get("unsubscribe_token"), cfg["app_url"])
        subject, html_body, text_body = build_digest_email(
            matching, cfg["app_url"], is_test=False, unsubscribe_url=unsub_url
        )
        ok, provider_id, err = _send_via_resend(
            cfg["api_key"], cfg["from_email"], sub["email"], subject, html_body, text_body,
            unsubscribe_url=unsub_url,
        )
        attempted += 1
        if ok:
            sent += 1
        else:
            failed += 1
            errors.append(f"{sub['email']}: {err}")

        with db_session(conn_string) as (_, cur):
            _log_email_attempt(cur, sub["email"], subject, len(matching), ok, provider_id, err, schema=sc)

        if idx < len(subs) - 1:
            time.sleep(0.6)

    return {
        "attempted": attempted,
        "sent": sent,
        "failed": failed,
        "errors": errors,
    }


def send_test_email(target_email: str | None = None, conn_string: str | None = None) -> dict:
    """
    Sends a realistic condensed 2-bet sample email via Resend so the admin can verify
    RESEND_API_KEY, sender domain, and formatting before games hit the 96h/48h marks.
    """
    cfg = get_resend_config()
    if not cfg["configured"]:
        raise RuntimeError("RESEND_API_KEY is not set. Add it to .env and restart the server.")

    sc = get_db_schema()
    recipients_info = []
    if target_email and target_email.strip():
        clean_email = target_email.strip().lower()
        with db_session(conn_string) as (_, cur):
            cur.execute(
                f"SELECT id, email, unsubscribe_token FROM {sc}.email_subscribers WHERE email = %s",
                (clean_email,),
            )
            row = cur.fetchone()
            tok = row["unsubscribe_token"] if row else None
            if row and not tok:
                tok = secrets.token_urlsafe(32)
                cur.execute(
                    f"UPDATE {sc}.email_subscribers SET unsubscribe_token = %s WHERE id = %s",
                    (tok, row["id"]),
                )
        recipients_info = [{"email": clean_email, "unsubscribe_token": tok}]
    else:
        with db_session(conn_string) as (_, cur):
            cur.execute(
                f"""
                SELECT id, email, unsubscribe_token
                FROM {sc}.email_subscribers
                WHERE active = 1 AND COALESCE(unsubscribed, 0) = 0
                ORDER BY id ASC
                """
            )
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                if not r.get("unsubscribe_token"):
                    tok = secrets.token_urlsafe(32)
                    cur.execute(
                        f"UPDATE {sc}.email_subscribers SET unsubscribe_token = %s WHERE id = %s",
                        (tok, r["id"]),
                    )
                    r["unsubscribe_token"] = tok
            recipients_info = rows
    if not recipients_info:
        raise RuntimeError("No recipient specified and no active subscribers on the email list.")

    sample_bets = [
        {
            "game_id": 0,
            "model_version": "v2",
            "matchup": "CIN @ CLE",
            "venue_name": "Huntington Bank Field",
            "kickoff_utc": "2026-12-06T18:00:00Z",
            "strategy": "v2_2d_under",
            "side": "Under",
            "sportsbook": "BetMGM",
            "line": 42.5,
            "american_odds": -108,
            "predicted_deviation": -3.77,
            "ev_pct": 19.4,
            "pred_wind_mph": 20.7,
            "pred_rain_in": 0.023,
            "pred_snow_in": 0.0,
            "pred_temp_f": 41.0,
            "stake": 100.0,
        },
        {
            "game_id": 0,
            "model_version": "v2",
            "matchup": "BUF @ NE",
            "venue_name": "Gillette Stadium",
            "kickoff_utc": "2026-12-06T21:25:00Z",
            "strategy": "v2_4d_under",
            "side": "Under",
            "sportsbook": "DraftKings",
            "line": 43.5,
            "american_odds": -105,
            "predicted_deviation": -2.41,
            "ev_pct": 11.2,
            "pred_wind_mph": 17.8,
            "pred_rain_in": 0.025,
            "pred_snow_in": 0.0,
            "pred_temp_f": 37.7,
            "stake": 100.0,
        },
    ]

    sent = failed = 0
    errors = []
    for idx, rcpt_info in enumerate(recipients_info):
        rcpt = rcpt_info["email"]
        unsub_url = build_unsubscribe_url(rcpt_info.get("unsubscribe_token"), cfg["app_url"])
        subject, html_body, text_body = build_digest_email(
            sample_bets, cfg["app_url"], is_test=True, unsubscribe_url=unsub_url
        )
        ok, provider_id, err = _send_via_resend(
            cfg["api_key"], cfg["from_email"], rcpt, subject, html_body, text_body,
            unsubscribe_url=unsub_url,
        )
        if ok:
            sent += 1
        else:
            failed += 1
            errors.append(f"{rcpt}: {err}")
        with db_session(conn_string) as (_, cur):
            _log_email_attempt(cur, rcpt, subject, len(sample_bets), ok, provider_id, err, schema=sc)
        if idx < len(recipients_info) - 1:
            time.sleep(0.6)

    return {
        "sent": sent,
        "failed": failed,
        "recipients": [r["email"] for r in recipients_info],
        "errors": errors,
    }


def build_scrape_alert_email(
    run_id: int | None,
    status: str,
    issues: list[dict],
    stats_summary: dict | None,
    app_url: str,
    is_test: bool = False,
) -> tuple[str, str, str]:
    """
    Builds (subject, html_body, text_body) for an admin scrape-health alert email
    whenever game, odds, or weather fetching fails or degrades.
    """
    prefix = "[TEST] " if is_test else ""
    cats = []
    for item in issues:
        cat = str(item.get("category") or "Scrape").strip()
        if cat not in cats:
            cats.append(cat)
    cat_summary = ", ".join(cats[:3]) if cats else "Scrape Issue"
    if len(cats) > 3:
        cat_summary += f" +{len(cats) - 3}"

    sev_label = "FAILED" if status == "error" else "WARNING"
    subject = f"{prefix}[NFL Weather ALERT] Scrape {sev_label}: {cat_summary}"

    stats = stats_summary or {}
    run_label = f"#{run_id}" if run_id is not None else "N/A"
    ts_now = _utc_now_iso()
    admin_url = f"{app_url}/admin" if not app_url.endswith("/admin") else app_url

    text_lines = [
        f"{'TEST ' if is_test else ''}NFL Weather Scraper Alert ({sev_label})",
        "=" * 60,
        f"Run ID:            {run_label}",
        f"Timestamp (UTC):   {ts_now}",
        f"Status:            {status}",
        f"Games Updated:     {stats.get('games_updated', '—')}",
        f"Odds Rows Saved:   {stats.get('odds_rows_saved', '—')}",
        f"Weather Saved:     {stats.get('weather_rows_saved', '—')}",
        "",
        f"Issues Detected ({len(issues)}):",
    ]
    for i, item in enumerate(issues, 1):
        cat = item.get("category") or "Scrape"
        detail = item.get("detail") or ""
        text_lines.append(f"  {i}. [{cat}] {detail}")
    text_lines.append("")
    text_lines.append(f"Admin Dashboard: {admin_url}")
    text_body = "\n".join(text_lines)

    issue_rows_html = []
    for item in issues:
        cat = html.escape(str(item.get("category") or "Scrape"))
        detail = html.escape(str(item.get("detail") or "")).replace("\n", "<br/>")
        badge_bg = "#ef4444" if "fatal" in cat.lower() or status == "error" else "#f59e0b"
        issue_rows_html.append(
            f"""
            <tr>
              <td style="padding:10px;border-bottom:1px solid #1e293b;vertical-align:top;white-space:nowrap;">
                <span style="display:inline-block;padding:3px 8px;border-radius:999px;background:{badge_bg};color:#0b1120;font-weight:700;font-size:11px;">
                  {cat}
                </span>
              </td>
              <td style="padding:10px;border-bottom:1px solid #1e293b;color:#e2e8f0;font-size:13px;line-height:1.45;word-break:break-word;">
                {detail}
              </td>
            </tr>
            """
        )

    banner = (
        '<div style="background:#78350f;color:#fef3c7;padding:8px 12px;border-radius:6px;'
        'font-size:12px;margin-bottom:14px;"><strong>TEST ALERT:</strong> Sample scrape error notification verifying ADMIN_EMAIL delivery.</div>'
        if is_test else ""
    )
    accent = "#ef4444" if status == "error" else "#f59e0b"

    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:20px;background:#0b1120;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <div style="max-width:680px;margin:0 auto;background:#111827;border:1px solid #24324d;border-radius:12px;padding:22px;">
    {banner}
    <div style="display:inline-block;padding:3px 9px;border-radius:999px;background:{accent};color:#0b1120;font-weight:700;font-size:11px;letter-spacing:0.05em;margin-bottom:10px;">
      SCRAPE {sev_label}
    </div>
    <h2 style="margin:0 0 6px;color:#f8fafc;font-size:19px;">
      NFL Weather Scraper Alert &mdash; {html.escape(cat_summary)}
    </h2>
    <p style="margin:0 0 14px;color:#94a3b8;font-size:13px;">
      Run {html.escape(run_label)} &middot; {html.escape(ts_now)} &middot;
      Games: <strong style="color:#f8fafc;">{html.escape(str(stats.get('games_updated', '—')))}</strong> &middot;
      Odds: <strong style="color:#f8fafc;">{html.escape(str(stats.get('odds_rows_saved', '—')))}</strong> &middot;
      Weather: <strong style="color:#f8fafc;">{html.escape(str(stats.get('weather_rows_saved', '—')))}</strong>
    </p>
    <table style="width:100%;border-collapse:collapse;background:#0f172a;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">
      <thead>
        <tr style="background:#151f33;color:#94a3b8;font-size:11px;text-transform:uppercase;letter-spacing:0.05em;">
          <th style="padding:9px 10px;text-align:left;">Category</th>
          <th style="padding:9px 10px;text-align:left;">Issue Details</th>
        </tr>
      </thead>
      <tbody>
        {"".join(issue_rows_html)}
      </tbody>
    </table>
    <div style="margin-top:18px;">
      <a href="{html.escape(admin_url)}" style="display:inline-block;padding:9px 16px;background:#2563eb;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:600;font-size:13px;">
        Open Admin Panel &rarr;
      </a>
    </div>
    <p style="margin:16px 0 0;color:#64748b;font-size:11px;">
      Automated scraper health alert sent to ADMIN_EMAIL. Duplicate alerts with the same category are throttled during the cooldown window.
    </p>
  </div>
</body>
</html>"""

    return subject, html_body, text_body


def send_scrape_error_alert(
    run_id: int | None,
    status: str,
    issues: list[dict],
    stats_summary: dict | None = None,
    conn_string: str | None = None,
    cooldown_hours: float | None = None,
    is_test: bool = False,
) -> dict:
    """
    Sends an alert email to `ADMIN_EMAIL` (configured in `.env`) when scraping
    encounters game, odds, weather, or fatal errors. Uses `email_logs` to throttle
    identical repeated alerts within `ADMIN_ALERT_COOLDOWN_HOURS` (default: 6h).
    Never raises an exception so scrape execution is never disrupted.
    """
    if not issues:
        return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "no_issues"}

    try:
        cfg = get_resend_config()
        if not cfg["configured"]:
            return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "RESEND_API_KEY not configured"}
        recipients = cfg.get("admin_emails") or []
        if not recipients:
            return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": "ADMIN_EMAIL not configured"}

        subject, html_body, text_body = build_scrape_alert_email(
            run_id=run_id,
            status=status,
            issues=issues,
            stats_summary=stats_summary,
            app_url=cfg["app_url"],
            is_test=is_test,
        )

        if cooldown_hours is None:
            try:
                cooldown_hours = float(os.environ.get("ADMIN_ALERT_COOLDOWN_HOURS", "6"))
            except (TypeError, ValueError):
                cooldown_hours = 6.0

        sc = get_db_schema()
        if not is_test and cooldown_hours > 0:
            cutoff_iso = (
                datetime.datetime.now(datetime.timezone.utc)
                - datetime.timedelta(hours=cooldown_hours)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                with db_session(conn_string) as (_, cur):
                    cur.execute(
                        f"""
                        SELECT sent_at FROM {sc}.email_logs
                        WHERE recipient = ANY(%s)
                          AND subject = %s
                          AND status = 'sent'
                          AND sent_at >= %s
                        ORDER BY id DESC LIMIT 1
                        """,
                        (recipients, subject, cutoff_iso),
                    )
                    recent = cur.fetchone()
                if recent:
                    return {
                        "attempted": 0,
                        "sent": 0,
                        "failed": 0,
                        "skipped_reason": f"cooldown ({cooldown_hours:g}h; last sent {recent['sent_at']})",
                    }
            except Exception:
                # If DB is unreachable during a fatal error, still proceed to send the alert!
                pass

        attempted = sent = failed = 0
        errors = []
        for idx, rcpt in enumerate(recipients):
            ok, provider_id, err = _send_via_resend(
                cfg["api_key"], cfg["from_email"], rcpt, subject, html_body, text_body
            )
            attempted += 1
            if ok:
                sent += 1
            else:
                failed += 1
                errors.append(f"{rcpt}: {err}")
            try:
                with db_session(conn_string) as (_, cur):
                    _log_email_attempt(cur, rcpt, subject, 0, ok, provider_id, err, schema=sc)
            except Exception:
                pass
            if idx < len(recipients) - 1:
                time.sleep(0.6)

        return {
            "attempted": attempted,
            "sent": sent,
            "failed": failed,
            "recipients": recipients,
            "errors": errors,
        }
    except Exception as exc:
        return {"attempted": 0, "sent": 0, "failed": 0, "skipped_reason": f"alert_error: {exc}"}
