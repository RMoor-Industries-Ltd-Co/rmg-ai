# gnu_ingest — GNUVERSE media ingestion (GNU-DES-001)

A small, persistent, **read-only** worker. It watches a Dropbox intake, registers each file once,
verifies content hashes, classifies by explicit rules, **plans** (never performs) destination
routing, and writes asset-reference records for Master Atelier. It runs on a server, so it keeps
working while personal workstations are off.

**Status: built and tested; not deployed; not connected to any real Dropbox.** No Dropbox
credential exists yet (see *Activation*). Routing is dry-run only and cannot be turned on by a flag.

## Safety properties (each is enforced in code and covered by `tests/ingest_service/`)

| Requirement | How |
|---|---|
| Preserve originals / no deletion | The Dropbox client can call only `list_folder`, `list_folder/continue`, `get_metadata`, `download` (+ token refresh). No write, move, delete, upload or share endpoint exists; a test asserts the allowlist and that the module never names one. Nothing is ever written to Dropbox. |
| No automatic deletion anywhere | Source deletions are only *recorded* (`source_deleted`); every record and handoff file is kept. Failed work parks as `dead` for a human. |
| No corporate M3 access / no domain expansion | Reads only an explicit path allowlist (`GNU_INGEST_PATHS`); default is **top-level files only** — no folder is ever entered. Enforced on scan, metadata and download. Classification leaves `domain: "unassigned"` and `reviewRequired: true`; ingestion never decides business vs personal. |
| No credentials in GitHub | Credentials are environment-only (Doppler). `Config.__repr__` redacts them; error text is scrubbed; a test searches the state DB for the token. `.env.example` holds names only. |
| No live routing | `router.plan()` records a path. There is no copy/move/delete code. `router.apply()` raises. Setting `GNU_INGEST_LIVE_ROUTING` makes the worker refuse to start. |
| Idempotent | Unique on `(source, source_id, rev)`. Repeating a scan changes nothing; a new revision is a new asset and the old one is kept. |
| Content-hash verification | Bytes are streamed (never stored on disk) and hashed with Dropbox's `content_hash` algorithm and SHA-256 in one pass; a mismatch is **quarantined**, not retried into acceptance. Files over `GNU_INGEST_MAX_VERIFY_BYTES` are registered by Dropbox's hash only and flagged `metadata-only`. |
| Concurrency protection | A lease row makes the worker single-flight; a second worker exits without touching anything; expired leases are taken over. |
| Retry handling | Client: bounded retries on 429/5xx/network with `Retry-After`. Per asset: exponential backoff with jitter, then `dead` after `GNU_INGEST_MAX_ATTEMPTS`. A whole-tick failure never kills the loop. |
| Persistent state | SQLite (WAL) in `GNU_INGEST_STATE_DIR`: assets, scan cursors (incremental), lease, event log. Rebuildable from Dropbox, because Dropbox stays the source of truth. |

## Usage

```bash
python -m gnu_ingest doctor                       # config + credential presence (values never shown)
python -m gnu_ingest tick                         # one scan + process pass
python -m gnu_ingest loop                         # persistent worker (SIGTERM-safe)
python -m gnu_ingest status                       # counts by status
python -m gnu_ingest acceptance --path /20261209_150447.jpg   # end-to-end check for one file
# development without Dropbox: add  --local-dir <directory>
```

Rules live in `rules.toml` (first match wins, validated at load: unknown keys, bad regexes, absolute
or `..` destinations and unknown placeholders are rejected). Unmatched files go to
`GNUVERSE-Intake/_review/…`. Dry-run destination for the candidate photo:
`GNUVERSE-Intake/photos/2026/2026-12/20261209_150447.jpg`.

## Master Atelier handoff

One JSON file per `(content hash, revision)` in `<state>/handoff/master-atelier/`, written
atomically (repeatable, never half-written). Schema `gnuverse.asset-ref/v1`: `assetRef`
(`gnu-asset:dbxch:<dropbox content_hash>`), source id/path/rev, size, mime, capture time, both
content hashes and how they were verified, classification (`domain: unassigned`,
`reviewRequired: true`), `plannedDestination {mode: "dry-run"}`, `originalPreserved: true`,
`deleteAllowed: false`. It is a **reference**, never the media. **No existing PIAAR contract defines
an asset-reference shape**, so this schema is *proposed* and needs a contract home; how Master
Atelier *consumes* these files (a Gateway endpoint or an ALLEN MCP tool reading the shared volume)
is not built and needs approval.

## Existing-implementation findings (read-only discovery, 2026-12-11)

* **`gnuverse-estate-file-cleanup` was not found.** Not in any attached GitHub repository
  (code search: 0 hits; checked `rmg-ai`, `rmg-creator-os`, `rmg-piaar-mcps`, `rmg-piaar-system`,
  `rmg-preview-gateway`, `rahm-life-binder`, `1-luv-website1`), not in the claude.ai skill catalog,
  and not in Google Drive, Notion or ClickUp. No computer is attached to this session. It most
  likely exists only on a workstation as a local skill. **It has not been published to an authorized
  repository, as far as this session can see.** This service was therefore built fresh; nothing was
  copied from or claimed to extend it. *Action:* point to the package (or run it where it lives and
  hand it over) so any hard-won rules can be folded into `rules.toml`.
* **Existing capabilities in `rmg-ai`:** ALLEN's `media.py` analyses media with vision/transcription
  but does no ingestion, registration or hashing; `tools_gdrive.py` offers Drive read/write tools (and
  `drive_delete_file`, which this service deliberately does not use); `scheduler.py` is an in-process
  APScheduler tied to ALLEN; the PIAAR MCP hub (`/mcp`) publishes ALLEN's tools. **No Dropbox code
  exists in any in-scope repository.** `rahm-health-os` has a Dropbox source-vault design for
  *personal health* data; it was deliberately not read or reused (personal domain, separately gated).
* **No Dropbox credential exists** in Doppler projects `allen-i-verse`, `rmg-piaar-mcp-bus` or
  `rmg-piaar-system` (names checked, values never read). Credentials must be created.

## Host recommendation (API-level evidence only; SSH is not authorized)

| | Algebra `02_Algebra-Social-AI` | Trigonometry `05_Trigonometry-Social-Atelier` |
|---|---|---|
| Address | 74.207.230.232 | 45.33.96.135 |
| Size | 2 vCPU / 4 GB / 80 GB | 4 vCPU / 8 GB / 160 GB |
| Runs (from repo docs) | ALLEN production, exam-prep | creator-os control plane: gateway, dashboard, Postgres, Redis, Caddy |
| CPU, last 24 h | avg 9.4, max 27 (of 200) | avg 30.9, max 44 (of 400) |
| Transfer used / quota | 0.1 GB / 4000 GB | 0.2 GB / 5000 GB |
| Linode backups | on | off |

**Recommend Algebra.** Both are lightly loaded and either can run a 256 MB, stdlib-only worker that
stores no media. Algebra gives a separate failure domain from the Master Atelier control plane (an
ingestion fault cannot touch Postgres/gateway), already follows the `doppler run -- docker compose`
deploy pattern, and has backups on. The worker is capped at 0.5 CPU / 256 MB so it cannot starve
ALLEN. Trigonometry is the fallback if Atelier adjacency matters more than isolation.
**Not verifiable without SSH** (so run this preflight, read-only, before activation): free RAM and
disk (`free -m; df -h /`), Docker state (`docker ps`), listening ports (`ss -ltn`), and whether
`~/allen` already runs a Doppler token for a different project.

## Activation — exact steps and approvals (nothing below has been done)

1. **Founder approval: Dropbox app.** Create a *Scoped access* app at dropbox.com/developers with
   **only** `files.metadata.read` and `files.content.read`. Choose access type deliberately:
   *App folder* is safest but phones would have to upload into `/Apps/<name>/`; *Full Dropbox*
   matches the phone's root-level upload (`/20261209_150447.jpg`) but the token can then see the
   whole account — the code's allowlist is the only brake, so **confirm the M3 is not signed into
   this Dropbox account** before choosing it.
2. Get an offline refresh token (on your own machine; the code is single-use; do not paste the
   secrets into chat):
   ```bash
   open "https://www.dropbox.com/oauth2/authorize?client_id=$APP_KEY&response_type=code&token_access_type=offline"
   curl -s https://api.dropbox.com/oauth2/token -d code=$CODE -d grant_type=authorization_code -u "$APP_KEY:$APP_SECRET"
   ```
3. **Founder approval: Doppler project** `gnu-ingest` (own project = least privilege; not the
   70-secret `allen-i-verse`):
   ```bash
   doppler projects create gnu-ingest
   doppler secrets set DROPBOX_APP_KEY DROPBOX_APP_SECRET DROPBOX_REFRESH_TOKEN --project gnu-ingest --config prd
   doppler configs tokens create algebra-ingest --project gnu-ingest --config prd --plain   # read-only service token
   ```
4. **Founder approval: SSH to Algebra** (not currently authorized) for the read-only preflight, then
   as the `deploy` user:
   ```bash
   git clone https://github.com/RMoor-Industries-Ltd-Co/rmg-ai.git gnu-ingest-src && cd gnu-ingest-src   # branch/PR must be merged first
   docker build -f gnu_ingest/Dockerfile -t gnu-ingest:0.1.0 .
   export DOPPLER_TOKEN=<the algebra-ingest token>
   doppler run -- docker compose -f infra/gnu-ingest/docker-compose.ingest.yml run --rm gnu-ingest python -m gnu_ingest doctor
   doppler run -- docker compose -f infra/gnu-ingest/docker-compose.ingest.yml run --rm gnu-ingest python -m gnu_ingest acceptance --path /20261209_150447.jpg
   doppler run -- docker compose -f infra/gnu-ingest/docker-compose.ingest.yml up -d      # only after acceptance PASSES
   ```
5. Decide how Master Atelier consumes `gnuverse.asset-ref/v1` records, and where the schema lives
   as a contract (proposal: RPS, alongside the GNUVERSE topology contract).

## Known gaps

* Live Dropbox calls are **untested against the real API** (no credentials); the client is tested
  against a faithful local stand-in covering list/continue/metadata/download, pagination, cursor
  reset, rate limits, 5xx, token expiry and tampered bytes. The acceptance command is the live check.
* The container image was **not built here** (no Docker daemon in the build sandbox); the compose
  file was validated with `docker compose config`.
* No published image/workflow: activation builds on the host. A GHCR publish workflow is a follow-up.
* No consumer for the handoff records yet; no live routing target chosen (Dropbox folder vs Drive
  library — an approval decision; copy-only, originals stay regardless).
* HEIC/video metadata, perceptual duplicates and `domain` assignment are out of MVP scope.
* A very large first sync is bounded by `GNU_INGEST_PATHS`; widen it only deliberately.
