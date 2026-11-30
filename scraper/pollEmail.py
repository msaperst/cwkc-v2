"""Run on an always-on host to wake the existing CWKC GitHub Actions importer.

Never fetches message bodies, marks mail read, or writes donation data. The
GitHub workflow owns ingestion and enforces the season/kill-switch gates.
"""
import imaplib
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

IMAP_SERVER = os.getenv("IMAP_SERVER", "imap.gmail.com")
EMAIL_ACCOUNT = os.getenv("EMAIL_ACCOUNT")
EMAIL_PASSWORD = os.getenv("EMAIL_APP_PASSWORD")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO", "msaperst/cwkc-v2")
MAILBOX = os.getenv("MAILBOX", "INBOX")
FROM_FILTER = os.getenv("FROM_FILTER", "lglforms-submissions@littlegreenlight.com")
POLL_SECONDS = int(os.getenv("IDLE_TIMEOUT_SECONDS", "60"))
HEARTBEAT_SECONDS = int(os.getenv("DISPATCH_INTERVAL_SECONDS", "300"))


def unread_lgl_uids():
    """Detect direct LGL notifications and possible approved staff forwards."""
    mail = imaplib.IMAP4_SSL(IMAP_SERVER, timeout=15)
    try:
        mail.login(EMAIL_ACCOUNT, EMAIL_PASSWORD)
        status, _ = mail.select(MAILBOX, readonly=True)
        if status != "OK":
            raise RuntimeError("Mailbox could not be selected")
        uids = set()
        for terms in (("UNSEEN", "FROM", f'"{FROM_FILTER}"'),
                      ("UNSEEN", "SUBJECT", '"Fwd: New Submission:"')):
            status, result = mail.uid("search", None, *terms)
            if status != "OK" or not result or result[0] is None:
                raise RuntimeError("IMAP search failed")
            uids.update(result[0].split())
        return frozenset(uids)
    finally:
        try:
            mail.logout()
        except (OSError, imaplib.IMAP4.error):
            pass


def trigger_github_action():
    """Dispatch the existing sheet-change workflow; do not log credentials."""
    response = requests.post(
        f"https://api.github.com/repos/{GITHUB_REPO}/dispatches",
        json={"event_type": "sheet-change", "client_payload": {"source": "imap-poller"}},
        headers={"Authorization": f"Bearer {GITHUB_TOKEN}",
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
        timeout=15,
    )
    if response.status_code != 204:
        raise RuntimeError(f"GitHub dispatch returned HTTP {response.status_code}")


def poll_once(previous_uids, last_dispatch, now):
    """Dispatch on new unread mail, or at least every five minutes.

    Retain prior state on errors so the next poll retries instead of silently
    treating a failed dispatch as a success.
    """
    uids = unread_lgl_uids()
    changed = bool(uids) and uids != previous_uids
    due = last_dispatch is None or now - last_dispatch >= HEARTBEAT_SECONDS
    if changed or due:
        trigger_github_action()
        print(f"CWKC update dispatched ({len(uids)} unread candidate messages).", flush=True)
        last_dispatch = now
    return uids, last_dispatch


def main():
    if not all((EMAIL_ACCOUNT, EMAIL_PASSWORD, GITHUB_TOKEN)):
        raise SystemExit("Missing EMAIL_ACCOUNT, EMAIL_APP_PASSWORD or GITHUB_TOKEN")
    if POLL_SECONDS < 1 or HEARTBEAT_SECONDS < 1:
        raise SystemExit("Polling and dispatch intervals must be positive")

    previous_uids, last_dispatch = frozenset(), None
    print(f"CWKC IMAP poller started; checking every {POLL_SECONDS}s.", flush=True)
    while True:
        try:
            previous_uids, last_dispatch = poll_once(
                previous_uids, last_dispatch, time.monotonic(),
            )
        except Exception as exc:
            print(f"CWKC poll failed ({type(exc).__name__}); retrying.", flush=True)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
