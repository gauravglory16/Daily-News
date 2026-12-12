"""Sends a short failure alert by email.

Called by main.py when a run fails, and by the workflow's `if: failure()` step
for failures that happen before Python starts (e.g. dependency install).
The alert never contains secrets; logs are redacted.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from .config import Secrets, load_settings
from .email_sender import build_message, get_sender
from .utils import redact

log = logging.getLogger(__name__)

MARKER = "output/.failure_notified"


def run_url() -> str:
    server, repo, run_id = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    return f"{server}/{repo}/actions/runs/{run_id}" if server and repo and run_id else ""


def send_failure_alert(reason: str, details: str = "") -> bool:
    settings = load_settings()
    secrets = Secrets.from_env()
    if secrets.missing_for_email() or not secrets.notify_emails:
        log.info("Email alerts not configured (GitHub's own failure notification still applies)")
        return False
    url = run_url()
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    reason, details = redact(reason)[:2000], redact(details)[-6000:]
    text = (f"The Global Daily Intelligence run failed at {when}.\n\nReason: {reason}\n\n"
            + (f"Workflow run and logs: {url}\n\n" if url else "")
            + (f"Details:\n{details}\n" if details else "")
            + "\nYou can re-run it from GitHub > Actions > Daily News Briefing > Run workflow.")
    html = (f"<div style='font-family:Arial,sans-serif;font-size:14px;color:#1d2733'>"
            f"<h2 style='color:#b42318;margin:0 0 10px'>Daily briefing failed</h2>"
            f"<p><b>When:</b> {when}<br><b>Reason:</b> {escape(reason)}</p>"
            + (f"<p><a href='{escape(url)}'>Open the workflow run and logs</a></p>" if url else "")
            + (f"<pre style='background:#f6f7fa;padding:10px;font-size:12px;white-space:pre-wrap'>{escape(details)}</pre>"
               if details else "")
            + "<p>Re-run it from GitHub &gt; Actions &gt; Daily News Briefing &gt; Run workflow.</p></div>")
    msg = build_message(sender=secrets.sender_email or "", sender_name="Global Daily Intelligence (alerts)",
                        recipients=secrets.notify_emails, subject="[FAILED] Global Daily Intelligence run",
                        text=text, html=html)
    try:
        get_sender(settings, secrets).send(msg)
    except Exception as exc:
        log.error("Failure alert could not be sent: %s", exc)
        return False
    marker = settings.root / MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(when, encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a failure alert email")
    parser.add_argument("--reason", default="The workflow failed before the newsletter could be generated.")
    parser.add_argument("--log-file", default="output/run.log")
    args = parser.parse_args(argv)
    logging.basicConfig(level="INFO")
    settings_root = load_settings().root
    if (settings_root / MARKER).exists():
        print("Failure alert already sent by the pipeline; skipping.")
        return 0
    log_path = settings_root / args.log_file
    details = log_path.read_text(encoding="utf-8", errors="replace")[-6000:] if log_path.exists() else ""
    send_failure_alert(args.reason, details)
    return 0


if __name__ == "__main__":
    sys.exit(main())
