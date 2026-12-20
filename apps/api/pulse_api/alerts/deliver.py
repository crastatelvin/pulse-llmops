"""Alert delivery: signed webhooks, Slack-compatible payloads, in-app records.

Delivery is best-effort with retries and is recorded on the event
(``notified_at``) so a later re-evaluation cannot notify twice for the same
incident.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from ..config import Settings
from ..db import Database

log = logging.getLogger("pulse.alerts.deliver")


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": event.get("event_id"),
        "type": "alert",
        "rule": event.get("rule"),
        "rule_id": event.get("rule_id"),
        "state": event.get("state"),
        "metric": event.get("metric"),
        "value": event.get("value"),
        "threshold": event.get("threshold"),
        "severity": event.get("severity"),
        "group": event.get("group"),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _slack_text(event: dict[str, Any]) -> dict[str, Any]:
    emoji = {"critical": ":rotating_light:", "error": ":x:", "warning": ":warning:"}.get(
        event.get("severity", "warning"), ":information_source:"
    )
    if event.get("state") == "resolved":
        headline = f":white_check_mark: RESOLVED {event.get('rule')}"
    else:
        headline = (
            f"{emoji} {str(event.get('severity', 'warning')).upper()} "
            f"{event.get('rule')} — {event.get('metric')} "
            f"{event.get('value')} vs {event.get('threshold')}"
        )
    return {
        "text": headline,
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": headline}},
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"group `{event.get('group')}` · rule `{event.get('rule_id')}`",
                    }
                ],
            },
        ],
    }


async def _post(
    settings: Settings, url: str, body: dict[str, Any], secret: str | None
) -> tuple[bool, str]:
    raw = json.dumps(body, separators=(",", ":")).encode()
    headers = {"content-type": "application/json", "user-agent": "pulse-alerts/2.0"}
    if secret:
        headers["x-pulse-signature"] = sign(raw, secret)
    last_error = ""
    for attempt in range(settings.webhook_max_retries):
        try:
            async with httpx.AsyncClient(timeout=settings.webhook_timeout_s) as client:
                response = await client.post(url, content=raw, headers=headers)
            if response.status_code < 300:
                return True, ""
            last_error = f"HTTP {response.status_code}"
            if response.status_code < 500:
                break
        except Exception as exc:
            last_error = str(exc)[:200]
        await _sleep(0.4 * (2**attempt))
    return False, last_error


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


async def deliver(
    db: Database, settings: Settings, project_id: str, transitions: list[dict[str, Any]]
) -> dict[str, int]:
    """Send every transition to the channels of its rule."""
    sent = failed = 0
    for event in transitions:
        channel_ids = event.get("channel_ids") or []
        if not channel_ids:
            continue
        channels = await db.fetch(
            """SELECT id::text, kind, config, signing_digest FROM channels
               WHERE project_id = %s::uuid AND enabled AND id = ANY(%s::uuid[])""",
            (project_id, channel_ids),
        )
        for channel in channels:
            config = channel.get("config") or {}
            if channel["kind"] == "in_app":
                continue
            url = config.get("url") or config.get("webhook_url")
            if not url:
                continue
            body = _payload(event)
            if channel["kind"] == "slack":
                body = _slack_text(event)
            ok, error = await _post(settings, url, body, config.get("secret"))
            if ok:
                sent += 1
            else:
                failed += 1
                log.warning("delivery failed channel=%s error=%s", channel["id"], error)
                await db.execute(
                    """UPDATE alert_events SET meta = coalesce(meta, '{}'::jsonb)
                         || jsonb_build_object('last_delivery_error', %s::text)
                       WHERE id = %s""",
                    (error, event.get("event_id")),
                )
        await db.execute(
            "UPDATE alert_events SET notified_at = now() WHERE id = %s AND notified_at IS NULL",
            (event.get("event_id"),),
        )
    return {"sent": sent, "failed": failed}


async def test_channel(db: Database, settings: Settings, channel: dict[str, Any]) -> dict[str, Any]:
    """Send a synthetic event so a channel can be verified before trusting it."""
    body = _payload(
        {
            "event_id": 0,
            "rule": "test channel",
            "metric": "p95_latency_ms",
            "value": 1234,
            "threshold": 500,
            "severity": "info",
            "state": "firing",
            "group": "test",
        }
    )
    config = channel.get("config") or {}
    url = config.get("url") or config.get("webhook_url")
    if not url:
        return {"ok": False, "error": "channel has no url"}
    ok, error = await _post(settings, url, body, config.get("secret"))
    return {"ok": ok, "error": error}
