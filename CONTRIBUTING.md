# Contributing

Thanks for taking a look. This is a small, single-maintainer project, so the
short version is: open an issue first for anything big, keep a pull request
small and focused, and let the tests show the change works.

Almali Library Curator for Plex deletes media. That makes every change a safety
change: a rule that removes the wrong item, or reports a deletion that did not
happen, is worse than a missing feature.

## Development setup

Python **3.11 or newer** is required (`requires-python = ">=3.11"` in
`pyproject.toml`). CI runs the suite on **Python 3.11, 3.12, 3.13 and 3.14**.

```bash
git clone https://github.com/almali-dev/almali-library-curator.git
cd almali-library-curator
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ALC_CONFIG_DIR=./config pytest
```

`ALC_CONFIG_DIR=./config` keeps the settings file, the SQLite database and the
secrets out of your home directory and inside the ignored `./config` folder.
Run the suite again before you open a pull request; it must be green.

### Browser checks

The full suite includes screen checks that measure the layout at 320 px wide in
headless Chromium. Install the optional browser extra and its browser to run them:

```bash
pip install -e ".[dev,browser]"
python -m playwright install --with-deps chromium
ALC_REQUIRE_OPTIONAL_TESTS=1 python -m pytest tests/packaging/test_ci_workflow.py tests/packaging/test_publish_workflow.py tests/web/test_browser_layout.py
```

Without `ALC_REQUIRE_OPTIONAL_TESTS=1`, those modules skip locally if PyYAML,
Playwright or Chromium is unavailable. CI installs both extras and Chromium,
and sets the flag: any collection or runtime skip in those three modules fails
CI instead of silently dropping coverage. Other opt-in checks (such as Docker)
keep their own guards. Publishing reuses this same CI workflow.

### Lint and type gates

After installing the pinned dev extra, run the same gates as CI:

```bash
python -m ruff check --no-cache .
python -m pyright --pythonpath "$(command -v python)"
```

The explicit Python path makes Pyright use the active environment's runtime
dependencies, including when invoked via `python -m`. These are initial,
intentionally limited baselines, not a claim that the project is fully typed:

| Gate | Current baseline | How to tighten |
| --- | --- | --- |
| Ruff | All discovered Python files; `E4` and `E9` (import placement and syntax), the whole `F` family (unused imports and variables, redefinitions, undefined names) and `B` (likely bugs: a bare `zip`, a closure over a loop variable, a blind `pytest.raises`). No general style gate yet. | Add the families in the [Lint roadmap](#lint-roadmap) order, one per change, after fixing their findings by hand; then consider formatting rules. The only exception is the F811 fixture ignore. |
| Pyright | Application package only, Python 3.11 semantics, `basic` mode. Six diagnostic families are disabled in `pyrightconfig.json`: `reportArgumentType`, `reportAttributeAccessIssue`, `reportCallIssue`, `reportOptionalMemberAccess`, `reportOptionalOperand`, `reportOptionalSubscript`. Other basic diagnostics remain active, including missing imports, undefined variables, assignment and return types. | Fix the underlying types and re-enable each diagnostic family, starting with `Settings.database_path` nullability and optional clients; then expand coverage to scripts/tests and consider `standard`/`strict`. |

The Pyright exceptions cover existing optional-path/client narrowing, protocols,
heterogeneous payloads and dynamic attributes. They also mask **new** errors of
those kinds until re-enabled; do not add more exceptions to hide regressions.
Ruff, Pyright, pytest, PyYAML and pytest-xdist are version-pinned in `dev`;
Playwright is pinned separately in `browser`. Upgrade pins deliberately and run
the suite and both gates before changing the baseline.

The runtime manifest carries only dependencies the code imports; the packaging
contracts enforce it (`test_every_runtime_dependency_is_imported` and the lock
reachability test in `tests/packaging/test_dependency_hashes.py`). Remove a
dependency only with a regenerated lock, and never hand-edit dependency hashes.

### CI tool pins, coverage and the lock tests

CI installs every tool it runs from `docker/dev-requirements.lock`, a
hash-pinned lock like the image's: the `dev` extra of `pyproject.toml`
(`pytest`, `pytest-cov`, PyYAML, `pytest-xdist`, `ruff`, `pyright`) plus the
`pip-audit` the audit job runs. pip installs it with `--require-hashes`, so no
job resolves a tool version from the index. The manifest and the `dev` extra
must agree; `tests/packaging/test_ci_workflow.py` fails when they drift.
Refresh the lock with [uv](https://docs.astral.sh/uv/) after changing either,
from the repository root:

```bash
uv pip compile docker/dev-requirements.in \
  -c docker/requirements.lock -c docker/build-requirements.lock \
  --universal --generate-hashes \
  --output-file docker/dev-requirements.lock
```

`--universal` resolves for the whole supported range at once, because the same
lock installs on Python 3.11 to 3.14. The two constraints keep the
dependencies shared with the image at the versions its locks pin, so CI tests
the runtime the image ships instead of a newer one.

CI reports test coverage on the same pytest run (`--cov=almali_library_curator
--cov-report=term-missing`) and fails on nothing yet: there is no threshold.
It also runs the cross-architecture lock tests of
`tests/packaging/test_dependency_hashes.py` on Python 3.12 before the suite.
Those download the locked wheels for both published architectures, so they
need network access; run them locally with:

```bash
ALC_LOCK_TESTS=1 python -m pytest tests/packaging/test_dependency_hashes.py
```

Publishing reuses this workflow, so no image is built or pushed before those
lock tests pass.

### Scan performance harness

The 1.0.0 gate in [docs/ROADMAP.md](docs/ROADMAP.md) asks for a scan of
5,000 movies and 300 series in under five minutes. `tests/perf` builds that
library (with seasons, episodes and a play history) on the fake Plex server
and runs the real scan path, `ScanRunner(settings).run("manual")`, with the
production defaults. It is the cold first scan: the sync also reads up to
3,000 items' metadata for their scores, at the default 20 requests per
second, so most of its time is that throttle. It takes about three minutes,
so it is opt-in and the default suite skips it:

```bash
ALC_PERF_TESTS=1 python -m pytest -s tests/perf
```

`-s` prints the measured time and the library size. The test fails when the
scan does not finish, or takes 300 s or more.

### Lint roadmap

`F` and `B` were added in one step: they are correctness rules, and a fix is a
behaviour question (an `F811` on a fixture import, a `B905` `zip` that is
deliberately uneven, a `B023` closure that really does run after its loop).
The rest is added the same way, one family per pull request and each one only
after the open pull requests against `main` have merged: every finding is read
and fixed by hand. Never `ruff check --fix` over a whole file, and never
`ruff format` a file you did not otherwise change; an import re-sort rewrites
every import block and collides with every open branch.

The planned order, with the findings measured on `main` before `F` and `B`
landed, so the size of each step is known:

1. `I` import sorting. `I001` alone touched 249 import blocks.
2. `UP` pyupgrade. `UP017` alone is 103 `datetime.timezone.utc` rewrites, and
   `UP037` wants the `from __future__ import annotations` quotes removed.
3. `SIM` simplifications, such as 11 `SIM105` sites that become
   `contextlib.suppress`.

Test modules share a fixture by importing it from a sibling test module, which
is the only way to share one without a `conftest.py`. The import carries
`# noqa: F401  (fixtures)`, and when a test parameter shadows that name the
module is listed under `[tool.ruff.lint.per-file-ignores]` for `F811`; nothing
else does. Renaming the fixture is not the fix, and a new per-file ignore needs
a reason in the pull request.

## Running locally

The app needs an owner login from the environment and has no built-in account.
For local development, export an example login of your own (this is an example to
type, **never a default in the code**):

```bash
export ALC_AUTH_USER=admin
export ALC_AUTH_PASSWORD=admin
ALC_CONFIG_DIR=./config flask --app almali_library_curator.wsgi run
```

Then open <http://127.0.0.1:5000>. A fresh install starts in dry-run mode, so
nothing is deleted while you develop.

## Test-first

Write the failing test first, through the public interface — the Flask test
client, the installer scripts or a fake Plex, Sonarr, Radarr, Tautulli or plex.tv server —
not a mock of the app's own code. Then make the smallest change that passes it.

1. **Red.** Add the smallest test that pins the rule you are about to implement,
   and run it. Paste the failure into the pull request description or the commit
   body if it is not obvious.
2. **Green.** Implement until that test passes.
3. **Triangulate.** Add the negative and boundary cases that actually protect the
   contract (at-the-threshold versus one day past it, a service that is
   unreachable, a request refused, a damaged scope).
4. **Refactor.** Clean up while the focused test stays green.

If a change genuinely cannot have a meaningful red — a passive documentation
change, for example — say so in the pull request and run the proportionate check
instead (the full suite, a build, a manual step) and report what you observed.
Never claim a failing test you did not see fail.

## Translations

The interface ships in **English, Catalan and Spanish** from day one, and every
user-facing string goes through a translation key: no literal copy in a
template, a script or the Python that builds a message. Add the key to all three
catalogs in `almali_library_curator/i18n/`:

- `en.json`
- `ca.json`
- `es.json`

The three files must hold the same keys with the same format fields; a test
enforces the parity, and another one fails on literal copy in either template
tree. If you add a sentence, add it three times.

## Commits

Use [Conventional Commits](https://www.conventionalcommits.org/): a type, an
optional scope, then a short imperative summary in the present tense.

```text
feat: delete through Plex when the responsible arr is absent or off
fix: give the active category filter a check icon, not only colour
test: refuse every mutating route without a CSRF token
docs: record the v0.15.0 delivery and the T12 review
build: vendor tabler 1.0.0-beta20 and local fonts
chore: release v0.15.0
```

Types used here: `feat`, `fix`, `test`, `docs`, `build`, `chore`, `refactor`.
Keep one behaviour per commit, and keep the tests and the docs for that
behaviour in the same commit, so a review can read them together.

## Release version pins

The release version lives in three places, and the release commit bumps all of
them together:

- `pyproject.toml` (`[project] version`),
- `almali_library_curator/__init__.py` (`__version__`),
- `install-unraid.sh` (`DEFAULT_IMAGE_TAG`, the image tag a fresh install
  pulls; the same file embeds the pinned `cosign` version and the sha256 of
  its published linux-amd64/linux-arm64 binaries).

`tests/packaging/test_unraid_installer.py` fails when the installer's pinned
version differs from `pyproject.toml`, so the bump cannot be forgotten. After
editing the installer, regenerate the checksum the guide tells owners to
verify, and commit it with the script:

```bash
sha256sum install-unraid.sh > install-unraid.sh.sha256
```

On a version tag the publish workflow signs the installer with
`cosign sign-blob` and publishes the bundle next to the image; do not create a
GitHub Release before v1.0.0 (see the roadmap's tagging discipline).

## Pull requests

- **Open an issue first** for a new feature, a behaviour change or anything that
  touches the removal lifecycle.
- **Keep it small**: aim for about **400 changed lines**, the size a reviewer can
  read in one pass. A change that grows past that is usually two changes; split
  it into chained pull requests rather than one large one.
- **Say what and why**, link the issue, and name the behaviour the tests pin.
- **Check before you ask for review**:
  - [ ] The failing test was observed before the fix, and `pytest` is green now.
  - [ ] New or changed user-facing strings exist in `en`, `ca` and `es`.
  - [ ] Docs are updated (`README.md`, the requirements or the plan when the
    behaviour they describe changed), and `CHANGELOG.md` has an entry under
    `## [Unreleased]`.
  - [ ] The commit titles are Conventional Commits.
- Do not bump the version, tag a release or publish anything: the maintainer
  owns versions and tags.

The pull request template repeats that checklist, so you can tick it there.

## Where the specification lives

- **Requirements** (the product contract, quoted verbatim where a rule, message
  or example must not drift):
  [`docs/Almali-Library-Curator-for-Plex.md`](docs/Almali-Library-Curator-for-Plex.md)
- **Version ladder**: [`docs/ROADMAP.md`](docs/ROADMAP.md)

Read the relevant spec before you change a rule. If the code and the spec
disagree, the spec wins until the maintainer decides otherwise; say so in the
issue instead of silently changing the behaviour.

## Security

Do **not** report a vulnerability in a public issue or pull request. Follow
[SECURITY.md](SECURITY.md) and use GitHub's private vulnerability reporting on
the repository's Security tab.

When you change something security-relevant (authentication, CSRF, the session
cookie, secret storage, log redaction or the outbound rule), say so in the pull
request: those paths are the ones that get a slower, closer read.

## Licence

By contributing you agree that your contribution is licensed under the **MIT
licence** of this project (see [LICENSE](LICENSE)). Only contribute code you
have the right to submit under that licence.

## Not affiliated with Plex

This project is not affiliated with or endorsed by Plex Inc. "Plex" is a
trademark of Plex, Inc. and is used only to say what this app works with.
