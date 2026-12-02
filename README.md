# Commonwealth Kiddush Cup (CWKC)

[CWKC](https://cwkc.org) is a static UVA–Virginia Tech fundraising competition website. Schools receive donations through their own **Little Green Light (LGL)** forms; Google Forms collects participation; GitHub Actions calculates and publishes the scoreboard. This repository **does not process payments**.

## How it works

1. LGL sends donation notifications (including approved staff forwards) to a dedicated Gmail inbox.
2. The always-on IMAP poller detects unread direct/forwarded notifications and dispatches GitHub Actions. The importer then deduplicates by LGL Submission ID and writes verified rows to the **private** season-specific donations Google Sheet.
3. A second importer counts Hanukkah and alumni-gathering participation from linked Google Forms response Sheets.
4. The calculator produces `public/assets/csv/results.csv`. GitHub Actions stores the published snapshot on `cwkc-results` and deploys the static site through GitHub Pages.
5. The same Forms importer prepares explicitly approved, optimized images. The updater publishes scores and photos to the same data branch.
6. A separate watchdog checks that ingestion continues during the event.

### Current production workflow

The IMAP poller checks for unread notifications every minute and dispatches the existing `sheet-change` GitHub workflow **whenever matching unread mail remains**. A successful dispatch is not an acknowledgement; the poller retries on each check until the importer marks the mail read. Existing Forms Sheet triggers and GitHub's best-effort five-minute cron also trigger the **same** season-gated scoring and photo publication logic. Form-submit triggers also notify photo reviewers when configured.

```mermaid
flowchart TB
    subgraph sources["Donation and participation sources"]
        LGL["UVA / VT LGL forms<br/>donations handled by Hillels"] --> MAIL["Dedicated Gmail inbox<br/>direct emails + validated forwards"]
        FORMS["2026 Hanukkah / gathering Forms"] --> RESP["Private Google response Sheets"]
    end

    subgraph updates["GitHub Actions: update.yml"]
        POLLER["Always-on IMAP poller<br/>matching unread mail"] --> DISPATCH["sheet-change repository dispatch"]
        DISPATCH --> GATE{"Eastern event window<br/>AND ingestion enabled?"}
        CRON["GitHub cron<br/>best-effort fallback"] --> GATE
        GATE -->|No| SKIP["Skip ingestion"]
        GATE -->|Yes| INGEST["Read unread LGL emails<br/>validate + deduplicate"]
        INGEST --> LEDGER["Private donations Sheet<br/>verified batch write + readback"]
        LEDGER --> SCORE["Calculate donation scores"]
        SCORE --> PARTICIPATION["Read Forms Sheets<br/>calculate participation scores"]
        PARTICIPATION --> CSV["Recomputed results.csv"]
        CSV --> CHANGED{"Public results or photos changed?"}
        CHANGED -->|No| NOCHANGE["No publication needed"]
        CHANGED -->|Yes| DATA["Commit changed CSV and/or photos to cwkc-results"]
        DATA --> RESULTDEPLOY["Deploy updated results"]
    end

    RESP --> APPROVAL["Image Approved + Image Alt Text on response row"]
    RESP -.-> REVIEW["Submit-trigger email to reviewers"]
    REVIEW -.-> APPROVAL
    APPROVAL -.-> DISPATCH
    DISPATCH -.-> PHOTOS["Forms importer: approved photos when enabled"]
    CRON -.-> PHOTOS
    APPROVAL --> PHOTOS
    PHOTOS --> CHANGED

    MAIL --> POLLER
    MAIL --> INGEST
    RESP --> PARTICIPATION

    subgraph public["Published website"]
        MAIN["Reviewed main branch<br/>HTML / JavaScript / CSS"] --> CODEDEPLOY["On main push: deploy.yml<br/>overlay latest scores + photos"]
        CODEDEPLOY --> PAGES["GitHub Pages: cwkc.org"]
        RESULTDEPLOY --> PAGES
    end
    DATA -.->|Current scores + photos overlay| CODEDEPLOY

    WATCH["Separate scheduled watchdog.yml<br/>read-only run/branch checks"] -.->|Failure or stale heartbeat| ISSUE["Operator GitHub issue"]
```

**Important boundaries:** The update workflow skips scoring outside the configured Eastern-time competition window or while `CWKC_INGESTION_ENABLED` is not `true`. Unread notifications are only acknowledged after the private ledger write is verified. A scoring source error blocks score publication; changed public data is committed to `cwkc-results` rather than to protected `main`. Both Pages deployment paths use attempt-specific artifacts and a bounded readiness check before deploying. The watchdog observes workflow health but does not read private donations. Photo publication is separately enabled with `CWKC_PHOTOS_ENABLED` and is not date-gated; see [photo moderation](docs/photos.md).

`main` is reviewed code and a **zeroed starter CSV**; `cwkc-results` holds the last published scoreboard and approved gallery. The poller at `scraper/pollEmail.py` must run on an **always-on host**; it dispatches GitHub Actions rather than parsing or acknowledging mail itself. See [Operations](docs/operations.md#run-the-imap-poller).

**2026 event:** November 30, 00:00 EST – December 7, 20:00 EST. The single season config is `public/assets/config/season.json`, using `America/New_York`. The Python gate enforces the exact configured instants; both GitHub cron and the independent scheduled watchdog are best-effort.

## Documentation

- **[Deploy your own CWKC](docs/deploy-your-own.md): complete fork-to-launch guide** for another Hillel pair, including LGL, Gmail, Sheets, Forms, GitHub Actions, Pages, customization and optional form-submit dispatch.
- [Development](docs/development.md): run locally, test, make code changes.
- [Forms and scoring](docs/forms.md): LGL schemas, normalization, participation rules and source access.
- [Photo moderation](docs/photos.md): upload access, approval notifications, publication and takedown.
- [Operations](docs/operations.md): poller setup, credentials, deployment, recovery and launch/cutoff.
- [GitHub issues](https://github.com/msaperst/cwkc-v2/issues): remaining launch tasks, improvements and future work. [2026 launch tracker #41](https://github.com/msaperst/cwkc-v2/issues/41).

## Quick start (no live credentials)

Requires Python 3.12 and Node.js 24:

~~~bash
npm ci
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r scraper/requirements-test.txt
python -m http.server 8000 --directory public
~~~

Browse http://localhost:8000. Run the test suites:

~~~bash
npm test
python -m pytest scraper/tests -q
npx playwright install chromium
npm run test:browser
~~~

**Privacy:** Never commit real LGL emails, donor records, credentials, raw photo uploads or staff/backend LGL form URLs. Source-of-truth payments must be reconciled privately with LGL. Running a live importer outside GitHub Actions can modify Sheets and Gmail flags even when the workflow's kill switch is off.
