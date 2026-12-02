# Operations

CWKC production uses an **always-on IMAP poller**, Google Forms Sheet-change dispatches, and the existing best-effort GitHub cron as a fallback to trigger the same GitHub Actions updater. The Hillels own financial reconciliation; the site only reports computed competition scores. Current launch and future tasks live in [GitHub issues](https://github.com/msaperst/cwkc-v2/issues), especially [#41](https://github.com/msaperst/cwkc-v2/issues/41).

## Access and configuration

Configure **Settings → Secrets and variables → Actions**. Do not store credentials or staff/backend form URLs in code, issues or screenshots.

| Name | Purpose |
| --- | --- |
| `EMAIL_ACCOUNT`, `EMAIL_APP_PASSWORD` (secrets) | Dedicated Gmail inbox for LGL notifications |
| `SPREADSHEET_KEY` (secret) | Private Donations workbook |
| GCP service-account JSON fields (secrets) | Reconstruct private `spreadsheet_credentials.json` for the import jobs |
| `CWKC_DONATIONS_WORKSHEET=entries_2026` (variable) | Exact current-season worksheet, shared by importer/scorer |
| `CWKC_INGESTION_ENABLED` (variable) | Literal `true` allows normal ingestion **only within the configured event window** |
| `CWKC_PHOTOS_ENABLED` (variable) | Literal `true` enables moderated photo synchronization and display independently of scoring |

The service account needs **Editor** access to the private Donations worksheet and read access to the 2026 participation response Sheets. For photos, enable the Drive API and separately grant Viewer access to both private upload folders. Do not assume the connected human Google account's permissions also apply to the service account. The workflow's GitHub token publishes `cwkc-results` and Pages with scoped job permissions.

## Run the IMAP poller

Use an always-on machine (e.g. a NAS or Linux host) with Python 3.12+. The poller only **checks for unread messages and dispatches** the existing GitHub workflow: it never downloads message bodies, modifies Gmail flags, or writes to Sheets.

1. Install `requests` and `python-dotenv` (both are in `scraper/requirements.txt`), ideally in a virtual environment.
2. Put the following in the **untracked** `scraper/.env` file on that host (never commit it):

   ```dotenv
   EMAIL_ACCOUNT=your-cwkc-inbox@example.org
   EMAIL_APP_PASSWORD=your-gmail-app-password
   GITHUB_TOKEN=your-fine-grained-github-token
   GITHUB_REPO=your-org/your-fork
   IDLE_TIMEOUT_SECONDS=60
   ```

   Use a fine-grained GitHub token with **Contents: Read and write** for the target repository (required by the repository-dispatch API). The old `GITHUB_EVENT_TYPE=lgl-form-submission` setting is obsolete; the poller always sends the existing `sheet-change` event. Keep `scraper/.env` owner-readable only.
3. From the repository root on that host, start `python -m scraper.pollEmail`. Run it under your normal always-on service manager (e.g. systemd with `Restart=always`), not an interactive terminal you will close. **Only one instance should run.**
4. Verify a `repository_dispatch` run of [Update results from multiple locations](https://github.com/msaperst/cwkc-v2/actions/workflows/update.yml) appears **on each check while any matching unread direct or forwarded LGL mail remains**, including on startup. A successful dispatch does not suppress later checks: only the importer acknowledges verified mail. An empty matching inbox produces a heartbeat but no dispatch. GitHub's original cron remains the periodic fallback. Existing Forms triggers remain active.

The GitHub job, not the poller, enforces season dates and `CWKC_INGESTION_ENABLED`. Outside the event window, GitHub's scheduled runs still skip scoring; stop the poller after the event when new-mail updates are no longer needed. If the host is offline, Forms triggers and the existing GitHub cron can still cause updates, although GitHub schedules may be delayed or skipped.

## Season timing and publishing

Canonical dates/timezone are in `public/assets/config/season.json`. For 2026: **Nov 30 00:00 EST – Dec 7 20:00 EST**. The JavaScript countdown displays Eastern dates/times regardless of the viewer's local timezone; the Python ingester compares offset-aware instants. The importer is dispatched by the poller, Forms triggers, and the original best-effort GitHub cron. The independent watchdog remains scheduled.

- `main`: reviewed code and a safe, zeroed starter `public/assets/csv/results.csv`.
- `cwkc-results`: latest published snapshot; website deployments overlay this branch's CSV so code changes cannot reset a live scoreboard.
- `update.yml`: triggered by `sheet-change` repository dispatch from the IMAP poller and existing Forms Sheet triggers, by the retained five-minute GitHub cron, or manually. Combines unread LGL ingestion and participation; only publishes changes. **All score updates still pass the same date/kill-switch gate.**
- `update.yml` also synchronizes approved images when `CWKC_PHOTOS_ENABLED=true`, including outside the scoring window. Both snapshots are stored on `cwkc-results`.
- `deploy.yml`: publishes reviewed static site plus current scores and validated photos. See [photo moderation](photos.md).
- `watchdog.yml`: attempts a best-effort scheduled ingestion health check twice hourly during the event, creating one operator issue for failures/staleness. It is not the ingestion scheduler.
- `test.yml`: Python/Jest/Playwright checks on PRs and `main`.

## Before kickoff

For 2026, the Alumni Gathering link opens November 28 at 00:00 EST, two days
before kickoff. Its explicit `data-open-from` timestamp in `public/index.html`
only changes link availability; the Hanukkah link, scoreboard and ingestion gate
keep the official competition dates. Early gathering submissions remain in the
response Sheet and are evaluated at kickoff. Review or remove the early-opening
attribute for the next season.

1. Reconcile genuine paid early gifts against LGL and exclude/resolve nonpaid staff/backend test submissions **privately**. Do not equate an email with a settled payment.
2. Confirm `entries_2026` has the 12 expected column headers ending in `submission id` and no stray test rows; the current 2026 Google Forms response sheets contain no synthetic test submissions. Photo approval is a separate publication decision.
3. Ensure every eligible early LGL notification is **unread**; the normal importer searches unread direct and approved forwarded notifications. Do not mark processed mail unread without reconciliation.
4. Run authorized read-only checks: `python -m scraper.getLglFormData --reconcile-only` from root; `python getGoogleFormData.py --dry-run` from `scraper/`. Verify the service account and target worksheet.
5. Confirm `cwkc-results` has the intended prelaunch snapshot, the public site shows **“The Cup Starts In”**, and monitor/backup operators receive alerts.
6. Start the poller on an always-on host and verify it dispatches when matching unread mail exists. With organizer approval, set `CWKC_INGESTION_ENABLED=true` at the official kickoff **Nov 30 00:00 EST** (Nov 29 22:00 Arizona). The next poller dispatch is then eligible to ingest.

**Do not change dates or manually run the live importer to force a prelaunch ingestion.** The kill switch gates GitHub Actions; it does **not** prevent a developer with live credentials from running a mutating Python script.

## During the event

- Inspect the **actual `repository_dispatch` event** and `recompute`/`deploy-results` jobs, not merely a green `check-window` gate. Confirm private Sheet IDs/counts, published CSV and live page match LGL's authoritative totals.
- A CSV unchanged from the last run can be correct; verify the poller or GitHub cron is dispatching and the workflow succeeds. The watchdog checks a successful ingestion heartbeat, not merely a new data commit.
- Successfully persisted LGL messages are marked Seen. Source IDs dedupe direct/forwarded deliveries; a source-ID collision, malformed form, unreliable Sheets readback, or unconfirmed IMAP acknowledgement blocks incomplete publication.
- Poller and Forms-triggered `sheet-change` updates share the same season gate; approved photos have an independent flag. Do not run multiple copies of the poller. Persistent unread mail can produce repeated dispatches; inspect the importer logs if the backlog does not clear. The workflow serializes updates and deduplicates by Submission ID.

## Recover a Pages-only failure

If recompute already committed the correct data to `cwkc-results` but Pages
failed, run **Deploy static content to Pages** on main. This redeploys the
current validated scores and photos without re-ingesting mail or Forms.
A normal sheet-change with unchanged data may skip deployment, so do not
replay donations or edit approval rows merely to recover Pages.

Both Pages workflows use artifact names scoped to the run and attempt, and
wait for the uploaded artifact ID to appear in the Actions API before deployment.
The bounded readiness check handles short artifact-listing delays. A persistent
GitHub service failure still needs a fresh deployment or failed-job retry.

## Pause, recover, close

1. Record failing run, latest known-good `cwkc-results` commit, Sheets row count/IDs and unread backlog. Keep donor details out of public logs/issues.
2. Set `CWKC_INGESTION_ENABLED=false` to stop **new** ingest jobs; this does not cancel one already running. Confirm whether the last job wrote Sheets or marked email Seen before any replay.
3. Investigate actual LGL payment/duplicate IDs, malformed source labels, service-account access, quota, batch verification, and Pages artifact/deployment errors. **Never** assume a successful HTTP append means rows persisted—our importer writes a contiguous explicit range and reads it back.
4. Fix with a PR or authorized credential adjustment. Missing or already-Seen messages require a deliberate reconciliation/replay plan; **never** indiscriminately clear a ledger or change flags in production.
5. Resume only within the official collection window after operator sign-off; verify results and close the watchdog incident after recovery.
6. At **Dec 7 20:00 EST**, the backend cutoff prevents new score ingestion/publication. Moderated photo updates can continue independently. Obtain final LGL reconciliation and organizer sign-off; do not extend the window to force a late import.

A code rollback or results-branch reset **does not undo private Sheet writes, email Seen flags, publicly exposed CSV history or cached data**. Never assume a short-lived test display erases published identities. Use [issue #41](https://github.com/msaperst/cwkc-v2/issues/41) for launch decisions and [#40](https://github.com/msaperst/cwkc-v2/issues/40) for monitoring owners; see [photo moderation](photos.md) for gallery recovery.
