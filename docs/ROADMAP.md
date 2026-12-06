# Version roadmap to 1.0.0

This app moves through pre-release versions to a publishable **1.0.0**. Versioning follows [SemVer](https://semver.org/) with one rule on top:

> **While pre-1.0, every completed ODD task bumps the MINOR number.** `0.MINOR.PATCH`.

- **MINOR** — one ODD task completed and verified (suite green, task closed in the feature document).
- **PATCH** — a fix landed inside an already-tagged milestone before the next one opens (for example a bug fix on the current minor). No new capability.
- **1.0.0** — T15 release verification passes: full suite green, 5,000-movie / 300-series scan under 5 minutes, packaging (T12) and Unraid delivery (T13) done, docs (T14) complete, naming checks (S10) clean. That tag, and only that tag, is publishable.
- **After 1.0.0** — normal SemVer: new capability bumps MINOR, fixes bump PATCH.

## Milestones

Current version: **v0.68.0**. Next: T17 (field test on the owner's Unraid server) and T18 (the Almali Smart Cache interface redesign), each taking the next free minor number; **v1.0.0** (T15) comes only after T17 and T18.

| Version | ODD task | Status | Content |
| --- | --- | --- | --- |
| `v0.1.0` | T1 | Done | Foundation: package, settings, SQLite migrations, logging, i18n scaffolding, health endpoint, CI |
| `v0.2.0` | T2 | Done | Plex client and sync: paged rate-limited reads, models, library/season/episode/user/history sync |
| `v0.3.0` | T3 | Done | Optional connections: Sonarr, Radarr, Tautulli, TMDB, host filesystem — each degrading cleanly when absent |
| `v0.4.0` | T4 | Done | Detection engine: the five categories, global thresholds, follower/watched/mid-show, one-sentence reasons |
| `v0.5.0` | T5 | Done | Protection engine: protected library, high rating, kept forever; checked at scan and at re-check |
| `v0.6.0` | T6 | Done | Removal lifecycle: candidate → marked → Leaving soon → grace → final re-check → deleted → recorded |
| `v0.7.0` | T7 | Done | Verified deletion and history: delete via Sonarr/Radarr with files, unmonitor, import exclusion, disk-confirmed, hardlink-aware freed space |
| `v0.8.0` | T8 | Done | Scan orchestration: schedule + on demand, last-scan stamp, dry run, global kill switch |
| `v0.9.0` | T9 | Done | Web UI: Tabler + HUD layer, the approved mockup's screens |
| `v0.10.0` | T9a | Done | Plex connection from the app: address and token (or Plex sign-in) in the wizard and Connections, token encrypted at rest |
| `v0.11.0` | T9b | Done | Plex library selection: only the chosen libraries are synced and curated |
| `v0.12.0` | T9c | Done | Plex sign-in: the PIN flow at plex.tv as the primary connection, server discovery, manual entry kept as the alternative |
| `v0.13.0` | T9e | Done | Robustness: a damaged scope never breaks a screen, a seasons scope never falls back to the series, the stored failure is a translation key |
| `v0.14.0` | T9d | Done | Optional Sonarr and Radarr: both switchable, Plex the only required connection, Plex as the deletion fallback |
| `v0.15.0` | T10 | Done | i18n completion (en/ca/es) and accessibility pass |
| `v0.16.0` | T11 | Done | Security hardening: owner login, session cookie, sign-in lockout, CSRF on every action, log redaction |
| `v0.17.0` | T12 | Done | Docker image (multi-arch, non-root, health check) and compose example |
| `v0.18.0` | T13 | Done | Unraid installer, uninstaller, CA template with icon |
| `v0.19.0` | T14 | Done | Docs: README, CHANGELOG, disclaimers, naming checks |
| `v0.20.0` | T11b | Done | Sonarr, Radarr, Tautulli and TMDB keys entered in the app, encrypted at rest |
| `v0.21.0` | T16 | Done | Security hardening from the review advisories: session lifetime, global sign-out, bounded lockout, pinned CI, signed image check in the installer |
| `v0.22.0` | Issues #21, #24–#29 | Done | Quick UI fixes: first-run target size, server picker legend, disabled-control hint, consistent ca/es terms, new-tab Plex sign-in |
| `v0.23.0` | Issues #17, #22 | Done | Success and error flash messages: check or warning icon, status or alert role |
| `v0.24.0` | Issues #16, #18–#20, #23 | Done | Safety UX: Plex sign-in status polling, kill-switch badges, safeguards on every Library tab, confirmations, error pages without navigation |
| `v0.25.0` | Issues #30, #31, #33 | Done | Security: installer owner name without line breaks, no version in the public health check, owner-only settings and database |
| `v0.26.0` | Issue #32 | Done | Image dependencies from hash-pinned lock files |
| `v0.27.0` | Issues #11, #13, #14 | Done | Performance: larger Tautulli pages, batched file refresh, indexed scheduler lookup |
| `v0.28.0` | Issues #3, #10 | Done | Plex sync: bulk season and episode reads, 20 requests per second by default, batched writes |
| `v0.29.0` | Issues #4, #5, #6 | Done | Performance: detection groups events and episodes once per scan; single-item detection for the final re-check and for "Mark for removal" |
| `v0.30.0` | Issues #7, #8, #9 | Done | Performance: one Library render per request, the users and the protections read once, the History page paginated and sorted on an index |
| `v0.31.0` | Issue #12 + follow-ups | Done | Sources panel reads the recorded disks; CSV tab and carriage-return escaping; users read once per detection pass; episode-play cancellation regression test |
| `v0.32.0` | Issues #34, #35 | Done | Detection: the series status is asked again on every pass; the disk-usage test brackets two live readings; the sources panel composition and the episode-play day are covered end to end |
| `v0.33.0` | 0.33 Public-ready | Done | Deletion-safety guards, atomic migrations with backups, pruning, release pipeline on `main` with CI gates, recoverable Unraid installer, bounded scan reports, security headers, documentation that matches the code |
| `v0.34.0` | 0.34 Field-test fixes | Done | The Radarr import exclusion uses the endpoint Radarr serves, a paged Plex read stops only on a short page, cancelling a failed removal reverts the arr side effects, a newly added season is not a stalled candidate, and the installer validates the manifest media path |
| `v0.35.0` | 0.35 Review follow-ups, installer and accessibility | Done | A cancellation claims the removal before reverting the arr side effects, the periodic VACUUM never stalls web writes, the installer keeps a valid manifest and its upgrade rollback keeps recovery state, History dates and CSV headers follow the language, and every page is labelled and keyboard-visible |
| `v0.36.0` | Issues #47, #48, #58, #60 | Done | Reasons are stored as keys and rendered in the reader's language, the language can be chosen in Settings, the Library and Protected tabs are paged in SQL, a scan skips unchanged files, and the Plex sync streams the library page by page |
| `v0.37.0` | Issues #92-#98, #102-#105 | Done | Sonarr monitoring writes only the monitoring flags, a cancelled removal reverts only what it changed, the installer upgrade validates the recorded app data path, the unused pydantic-settings dependency is gone, and the build tools, build-push-action and cosign-installer are up to date (cosign stays on v2) |
| `v0.38.0` | Issues #56, #106-#109 | Done | Radarr monitoring is written through the movie editor, each arr effect is recorded before it is applied, the Unraid installer pins its image version and always checks the signature (bootstrapping a verified cosign v2.6.5), version tags sign the installer, and the image runs Gunicorn 27 with ruff 0.17.5 |
| `v0.39.0` | Issues #15, #36, #42, #63-#65, #71, #74 | Done | Row actions keep the view, a danger style and a go-live confirmation guard deletions, the phone layout puts the list first, the container runs with least privilege and the password can come from a hash or a file, scans read history incrementally and keep TMDB answers, the sources panel keeps its record while services fail, the README leads with the published image, and a dry run checks foreign keys |
| `v0.40.0` | Issues #110, #111 | Done | Static assets are versioned, cached and gzipped, SQLite runs with synchronous=NORMAL and a 16 MiB cache, the Plex sync marks absent only what a complete section no longer lists, and the Unraid template opts into Watchtower updates again |
| `v0.41.0` | First-run setup (design 01) | Done | The home page opens with a five-step setup checklist (Plex, first analysis, libraries, optional connections, mode) while a required step is open, the header names the mode and the last and next analysis, and empty screens tell a never-analysed library from one with nothing to propose |
| `v0.42.0` | Connections cards (design 06) | Done | The Connections page shows one card per service with its state, what it adds and its own form in place, Plex first and marked required, one card open at a time, and the setup wizard uses the same cards |
| `v0.42.1` | Issues #118-#120 | Done | A Plex history entry without a rating key and a Tautulli history row with a null id no longer fail the whole scan, and a step that fails on a refused payload names the model, field and error type, never the value |
| `v0.42.2` | Issues #122-#123 | Done | The never-watched sentence, the sources panel and the excluded-users list count only users with a recorded play, with no number when nobody has played, and the container shows the app icon on the Unraid Docker tab |
| `v0.42.3` | Issues #125-#127 | Done | Tautulli history imports again (a movie row's empty episode and season numbers no longer refuse it), a failed step is reported as failed with its diagnostic, and the owner's Tautulli plays map by username |
| `v0.42.4` | Issues #114, #42 | Done | Each release proves the published image pulls without a login (a last Publish job pulls both architectures from an empty Docker config); the README says the package is public |
| `v0.43.0` | Issues #112, #113, #115 | Done | Every scan reads the whole Plex and Tautulli history so late plays are imported, About and Sign out move into the phone Menu, and an invalid password hash stays closed but names the variable and the recovery |
| `v0.44.0` | Issues #115, #128, #132, #134, #135, #136 | Done | The Candidates, Protected and Leaving soon lists sort by size, age, rating or time without plays, a read-only Duplicates view groups a title found in several libraries and the items holding several versions, the finished seasons of a running series become a category of their own, cards say what they delete and the owner picks the rating source, a removal another library still uses is refused, and the hash recovery hint no longer needs `ALC_AUTH_USER` |
| `v0.45.0` | Issue #139 | Done | Every item card shows the Plex poster, served by the app behind the login so the Plex token never reaches the browser, cached under `/config/posters`, with a neutral placeholder when there is none and a fail-fast rule so a Plex outage never holds a page |
| `v0.46.0` | Issues #141, #144, #145, #146 | Done | History cards show the Plex poster, Mark/Undo and the connection test fail fast instead of waiting on a hung Plex or service, each installation gets its own Plex client identifier, request bodies are capped at 1 MiB, the login guard groups IPv6 by /64 under a global ceiling, and the root-run installer and uninstaller validate every manifest path before use |
| `v0.47.0` | Issue #153 | Done | Bigger posters (128×192) and an IMDb link on every item card: the title page when Plex knows the id, an IMDb search for the title and year otherwise, so a title can be reviewed before it is marked |
| `v0.48.0` | Issues #147, #148 (part), #155, #156 | Done | Visible outcomes (a sticky result message, the page following a running scan and a Plex sign-in, a busy state on slow saves, a confirmation before forgetting a key), faster Library pages and indexes for the hot lookups, an Undo that no longer walks the cleanup backlog and fail-fast arr/TMDB calls on the request path, row and service actions that describe their own item, and an uninstaller that validates the recorded media path |
| `v0.49.0` | Issue #153 (follow-up) | Done | The IMDb link shows the IMDb logo with an "opens elsewhere" arrow, a hover lift, a focus ring and a tooltip, so it reads as a link |
| `v0.50.0` | Issue #162 | Done | The yellow IMDb button carries the IMDb score and a red Rotten Tomatoes button carries the Tomatometer, both from what Plex sends (migration 020) |
| `v0.51.0` | Issue #162 (follow-up) | Done | Smaller IMDb and Rotten Tomatoes badges inside the 44 px target, and the Rotten Tomatoes button on rows a pre-0.50 scan published |
| `v0.52.0` | Issue #148 (rest) | Done | The Library page starts at its h1 and each list has its own heading, the disabled Protected checkbox says why, History hides an unknowable disk and names the page "Page 2 of 3", and the unused Tabler vendor assets are gone |
| `v0.53.0` | Issue #133 | Done | Remove one version of a movie and keep the others: the Duplicates screen suggests keeping the highest resolution, the version goes through the grace period, final check, dry run and kill switch, it is removed through Plex only and never when it is the file Radarr manages (migration 021) |
| `v0.54.0` | Issue #162 (follow-up) | Done | The IMDb score and the Tomatometer come from the item's own Plex metadata when its library listing lacks them, read once per item and again after 30 days (migration 022) |
| `v0.55.0` | Issue #162 (follow-up) | Done | IMDb and TMDB score buttons instead of Rotten Tomatoes, since Plex rates series only with TMDB; every item is read again once for its scores (migration 023) |
| `v0.56.0` | Issue #175 | Done | A somewhat larger card poster: 160x240 from 480 px wide |
| `v0.57.0` | Issue #176 | Done | The Library lists filter by type: all, movies, series or seasons, with a count per type |
| `v0.58.0` | Issue #177 | Done | The Library lists sort by score (IMDb, else TMDB) and any sort can be reversed |
| `v0.58.1` | Issue #182 | Done | A kept or marked Candidates row shows its state badge until the next scan |
| `v0.59.0` | Issue #183 | Done | Every card names its Plex library, and the Library lists filter by it |
| `v0.59.1` | Issue #186 | Done | A dry run keeps what it read from Plex, so Keep forever, Mark and the library filter work in dry run |
| `v0.59.2` | Issue #188 | Done | The marked badge says it is for deletion: A eliminar / Per eliminar / To delete |
| `v0.60.0` | Issue #190 | Done | The Library card reads in one column: library, size and disk under the title, Plex, IMDb and TMDB ratings in one group |
| `v0.61.0` | Issue #193 | Done | A larger card title with its year, no visible Ratings label, the reason at the bottom of the card |
| `v0.62.0` | Issue #195 | Done | A kept row moves to Protected and a marked row to Leaving soon at once |
| `v0.63.0` | Issue #197 | Done | A row action moves the row without reloading the page |
| `v0.64.0` | Issues #201-#208 (Palette, Sentinel) | Done | Row actions keep focus and outcome, confirmation headings, pager keys and CSP hardening, Leaving soon type badges |
| `v0.65.0` | Issues #209-#218 (Bolt, Sentinel) | Done | Faster Library, Duplicates and History pages, bounded poster cache, per-request setup cached, Leaving soon paged, Tabler CSS 548 to 49 kB |
| `v0.66.0` | Issues #231-#234 (2026-12-05 audit) | Done | `ALC_*` values never written back to `settings.json`; a damaged settings file is reported, never overwritten, type-checked and backed up; whole-movie removals guard and prove every version; the kill switch's fail-closed value is pinned by a test. |
| `v0.67.0` | #236 (AUD-006, AUD-007, AUD-010 to AUD-016), #181, #192 | Done | Audit follow-ups: one shared deletion preflight, streamed Tautulli history, env ranges, OWASP scrypt, installer checksum, backup restore, i18n and badge fixes, atomic writes, CI pins and coverage, ruff F+B, Python 3.14 |
| `v0.68.0` | #236 (AUD-008, AUD-009), #192 | Done | Leaving soon promoted to Recommended and every Home; Keep forever protects the whole series; a rating that is not a number is rejected |
| `v1.0.0` | T15 | Planned | Release verification — **first publishable release** |

**T11b** (split from T11) shipped as v0.20.0. **T14a** (repository ready to publish: README, changelog, licence, security policy, contributing guide and templates; pulled forward from T14) shipped inside v0.16.0 and takes no number of its own.

`v0.10.0` sorts after `v0.9.0` as SemVer requires (numeric, not lexicographic). The two inserted tasks T9a and T9c shift the ladder; T15 stays `v1.0.0`.

## Tagging discipline

- Tags are annotated (`git tag -a`), named `v<version>`, created only by the orchestrator when a task closes, and pushed to `origin`.
- The version constants (`almali_library_curator/__init__.py` and `pyproject.toml`, kept in sync) are bumped in the same `chore:` commit the tag points at.
- Pre-1.0 tags are milestone markers; GitHub Releases start at `v1.0.0` (S8, T14). Every milestone is summarised in [`CHANGELOG.md`](../CHANGELOG.md).
- Tags follow the feature document: a tag exists only for a task whose row records its work-unit commits and green checks.
- The Almali rebrand is an identity change, not a capability milestone: it consumes no MINOR number and gets no tag, so the ladder above stays aligned to the v1 tasks T1–T15.
