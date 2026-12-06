"""Contracts for the reusable CI gate used by branch CI and releases."""
from __future__ import annotations

from pathlib import Path
import re
import tomllib

import pytest

yaml = pytest.importorskip("yaml", reason="PyYAML is not installed")
ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
PYPROJECT = ROOT / "pyproject.toml"
DEV_MANIFEST = ROOT / "docker/dev-requirements.in"
DEV_LOCK = ROOT / "docker/dev-requirements.lock"


def _pins(path: Path) -> dict[str, str]:
    """The ``name==version`` pins of a dev manifest or of its compiled lock."""
    pins: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        name, _, rest = line.partition("==")
        pins[name.lower()] = rest.split()[0]
    return pins


def _hashed_entries(path: Path) -> dict[str, dict[str, object]]:
    """``{name: {"version": str, "hashes": [str]}}`` from a hashed lock."""
    entries: dict[str, dict[str, object]] = {}
    entry = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        entry = f"{entry} {line}".strip()
        if entry.endswith("\\"):
            entry = entry[:-1].rstrip()
            continue
        name, _, rest = entry.partition("==")
        version = rest.split()[0] if rest else ""
        entries[name.lower()] = {
            "version": version,
            "hashes": re.findall(r"--hash=sha256:([0-9a-f]{64})", entry),
        }
        entry = ""
    return entries


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_ci_covers_the_release_branch_tags_and_pull_requests(workflow):
    triggers = workflow.get("on", workflow.get(True))
    assert {"main", "feature/almali-library-curator-v1"} <= set(triggers["push"]["branches"])
    assert triggers["push"]["tags"] == ["v*"]
    assert "pull_request" in triggers


def test_ci_is_reusable_and_read_only(workflow):
    assert "workflow_call" in workflow.get("on", workflow.get(True))
    assert workflow["permissions"] == {"contents": "read"}


def test_ci_tests_all_supported_pythons_from_committed_locks(workflow):
    job = workflow["jobs"]["test"]
    assert job["strategy"]["matrix"]["python-version"] == ["3.11", "3.12", "3.13", "3.14"]
    setup = next(s for s in job["steps"] if "setup-python@" in s.get("uses", ""))
    assert setup["with"]["python-version"] == "${{ matrix.python-version }}"
    install = next(s["run"] for s in job["steps"] if s.get("name") == "Install")
    assert "--require-hashes -r docker/requirements.lock" in install
    assert "--require-hashes -r docker/build-requirements.lock" in install
    assert '--no-build-isolation -e ".[dev,browser]"' in install
    # Existing behavior: pytest still runs the complete test discovery, not a
    # subset. S6 (#236) adds the coverage report on the same invocation.
    test = next(s["run"] for s in job["steps"] if s.get("name") == "Test")
    assert test.split()[:3] == ["python", "-m", "pytest"]
    assert "tests/" not in test


def test_ci_audits_the_locked_runtime(workflow):
    audit = workflow["jobs"]["audit"]
    commands = "\n".join(s.get("run", "") for s in audit["steps"])
    assert "python -m pip_audit" in commands
    assert "-r docker/requirements.lock" in commands
    assert "--disable-pip" in commands


def test_ci_builds_and_boots_the_image_without_silent_skips(workflow):
    job = workflow["jobs"]["docker"]
    assert job["env"]["ALC_DOCKER_TESTS"] == "1"
    commands = "\n".join(s.get("run", "") for s in job["steps"])
    assert "docker info" in commands
    assert "python -m pytest tests/packaging/test_docker_container.py" in commands


def test_ci_docker_job_installs_what_the_shared_conftest_imports(workflow):
    # tests/conftest.py imports Flask and the package, so pytest alone cannot
    # even collect the container test (run 43614261293 failed this way).
    job = workflow["jobs"]["docker"]
    commands = "\n".join(s.get("run", "") for s in job["steps"])
    assert "--require-hashes -r docker/requirements.lock" in commands
    assert '-e ".[dev]"' in commands


def test_ci_requires_optional_tests_and_installs_chromium(workflow):
    job = workflow["jobs"]["test"]
    assert job["env"]["ALC_REQUIRE_OPTIONAL_TESTS"] == "1"
    commands = "\n".join(s.get("run", "") for s in job["steps"])
    assert 'pip install --no-build-isolation -e ".[dev,browser]"' in commands
    assert "python -m playwright install --with-deps chromium" in commands


def test_ci_runs_lint_and_type_gates(workflow):
    commands = "\n".join(s.get("run", "") for s in workflow["jobs"]["test"]["steps"])
    assert "python -m ruff check --no-cache ." in commands
    assert "python -m pyright" in commands


def test_dev_and_browser_extras_pin_the_gate_tools():
    project = tomllib.loads(PYPROJECT.read_text())
    extras = project["project"]["optional-dependencies"]
    assert {"pytest", "PyYAML", "pytest-xdist", "ruff", "pyright"} <= {
        requirement.split("==")[0] for requirement in extras["dev"]
    }
    assert all("==" in requirement for requirement in extras["dev"])
    assert len(extras["browser"]) == 1
    assert extras["browser"][0].startswith("playwright==")


# --- S6 (#236): pinned tools, coverage, lock tests -------------------------


def test_ci_installs_every_tool_from_a_hash_pinned_lock(workflow):
    """No CI job may resolve a tool version from the index (S6)."""
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            for line in step.get("run", "").splitlines():
                if "pip install" not in line:
                    continue
                assert "--require-hashes" in line or '-e "' in line, (job["name"], line)
    install = next(s["run"] for s in workflow["jobs"]["test"]["steps"] if s.get("name") == "Install")
    assert "--require-hashes -r docker/dev-requirements.lock" in install
    # The audit tool and the container job's pytest come from the same lock.
    for job in ("audit", "docker"):
        commands = "\n".join(s.get("run", "") for s in workflow["jobs"][job]["steps"])
        assert "--require-hashes -r docker/dev-requirements.lock" in commands, job
        assert "pip install pip-audit" not in commands, job
        assert "pip install pytest" not in commands, job


def test_ci_reports_coverage_without_a_failing_threshold(workflow):
    """S6: coverage is reported, and nothing fails on it yet."""
    test = next(s["run"] for s in workflow["jobs"]["test"]["steps"] if s.get("name") == "Test")
    assert "--cov=almali_library_curator" in test
    assert "--cov-report=term-missing" in test
    assert "--cov-fail-under" not in test
    # The reporter ships in the dev extra and in the dev lock, so it runs.
    extras = tomllib.loads(PYPROJECT.read_text())["project"]["optional-dependencies"]["dev"]
    assert any(requirement.startswith("pytest-cov==") for requirement in extras)
    assert "pytest-cov" in _pins(DEV_MANIFEST)


def test_ci_runs_the_cross_architecture_lock_tests_before_the_suite(workflow):
    """S6: the ALC_LOCK_TESTS cases download both architectures' wheels."""
    job = workflow["jobs"]["test"]
    step = next(
        s for s in job["steps"]
        if s.get("name") == "Lock installs for the published architectures"
    )
    assert step["env"] == {"ALC_LOCK_TESTS": "1"}
    # One Python version is enough: the download is per architecture, not per runtime.
    assert step["if"] == "${{ matrix.python-version == '3.12' }}"
    assert "tests/packaging/test_dependency_hashes.py" in step["run"]
    names = [s.get("name") for s in job["steps"]]
    assert names.index("Lock installs for the published architectures") < names.index("Test")


def test_the_dev_manifest_pins_every_tool_and_matches_the_dev_extra():
    manifest = _pins(DEV_MANIFEST)
    declared = tomllib.loads(PYPROJECT.read_text())["project"]["optional-dependencies"]["dev"]
    # Every pin is exact: no range, no bare name.
    for line in DEV_MANIFEST.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            assert "==" in stripped, stripped
    # The dev extra and the manifest cannot drift apart.
    assert {name for name in manifest if name != "pip-audit"} == {
        requirement.split("==")[0].lower() for requirement in declared
    }
    for requirement in declared:
        name, _, version = requirement.partition("==")
        assert manifest[name.lower()] == version, requirement
    assert "pip-audit" in manifest


def test_the_dev_lock_is_hash_pinned_and_agrees_with_its_manifest():
    manifest = _pins(DEV_MANIFEST)
    lock = _hashed_entries(DEV_LOCK)
    assert set(lock) >= set(manifest)
    for name, version in manifest.items():
        assert lock[name]["version"] == version, name
        assert lock[name]["hashes"], name
    # The transitive tree is hashed too, not only the direct pins.
    assert all(entry["hashes"] for entry in lock.values())
    header = "\n".join(DEV_LOCK.read_text(encoding="utf-8").splitlines()[:3])
    assert "uv pip compile docker/dev-requirements.in" in header
    assert "--generate-hashes" in header


def test_every_action_is_pinned_to_a_commit(workflow):
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"actions/[^@]+@[0-9a-f]{40}", step["uses"])
    uses_lines = [line for line in WORKFLOW.read_text().splitlines() if "uses:" in line]
    assert all(re.search(r" # v\d+(?:\.\d+){0,2}$", line) for line in uses_lines)
