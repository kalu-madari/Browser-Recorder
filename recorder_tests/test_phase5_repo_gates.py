"""Repository-level quality gates for Phase 5 (TST-01, SAF-10, SAF-11)."""

import configparser
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

RETIRED_SCRIPTS = (
    "run_all.bat",
    "test_reliability_page_close.py",
    "test_reliability_post_bodies.py",
    "test_reliability_tx_id.py",
    "test_reliability_websockets.py",
)

MANIFEST_FILES = (
    "requirements.txt",
    "requirements.lock",
    "requirements-dev.txt",
)


def _read_lf_text(path: Path) -> str:
    """Read UTF-8 file text and assert strict LF line endings (no CR bytes)."""
    raw = path.read_bytes()
    assert b"\r" not in raw, f"{path.relative_to(REPO_ROOT)} must use LF line endings"
    return raw.decode("utf-8")


@pytest.mark.unit
def test_legacy_run_all_and_reliability_scripts_retired() -> None:
    """Confirm retired legacy scripts and root pytest.ini remain absent (TST-01)."""
    for rel_path in RETIRED_SCRIPTS:
        assert not (REPO_ROOT / rel_path).exists(), f"{rel_path} must remain retired"

    assert not (REPO_ROOT / "pytest.ini").exists(), "root pytest.ini must not exist"

    recorder_ini = REPO_ROOT / "pytest-recorder.ini"
    assert recorder_ini.is_file()
    parser = configparser.ConfigParser()
    parser.read(recorder_ini, encoding="utf-8")
    assert parser.get("pytest", "timeout_method") == "thread"


@pytest.mark.unit
def test_manifests_pinned_and_minimal() -> None:
    """Confirm runtime/dev manifests are pinned, minimal, and LF-ended (SAF-10)."""
    texts = {name: _read_lf_text(REPO_ROOT / name) for name in MANIFEST_FILES}

    req_lines = [line.strip() for line in texts["requirements.txt"].splitlines() if line.strip()]
    assert "playwright>=1.60.0,<1.66" in req_lines
    assert "# playwright-stealth>=1.0.6" in req_lines

    lock_lines = [
        line.strip()
        for line in texts["requirements.lock"].splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lock_lines == ["playwright==1.65.2", "greenlet==3.5.6"]
    lock_lower = texts["requirements.lock"].lower()
    for forbidden in ("pyee", "typing_extensions", "pyyaml"):
        assert forbidden not in lock_lower, f"{forbidden} must not appear in requirements.lock"

    dev_lines = [line.strip() for line in texts["requirements-dev.txt"].splitlines() if line.strip()]
    for expected in (
        "-r requirements.txt",
        "pytest>=8.4.2,<10",
        "pytest-timeout==2.4.0",
        "websockets==15.0.1",
        "PyYAML>=6.0.2,<7",
    ):
        assert expected in dev_lines, f"missing {expected!r} in requirements-dev.txt"


@pytest.mark.unit
def test_ci_workflow_schema_and_safety() -> None:
    """Confirm GitHub Actions CI workflow is safe, valid YAML, and Windows-ready (SAF-11)."""
    workflow_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert workflow_path.is_file()
    text = _read_lf_text(workflow_path)
    assert "--with-deps" not in text, "Linux-only --with-deps flag must not appear in Windows CI"

    data = yaml.safe_load(text)
    assert isinstance(data, dict)
    assert data.get("permissions") == {"contents": "read"}

    triggers = data.get("on", data.get(True))
    assert triggers is not None
    assert {"push", "pull_request", "workflow_dispatch"}.issubset(set(triggers))

    job = data["jobs"]["test"]
    assert job["runs-on"] == "windows-latest"
    assert job["timeout-minutes"] == 20
    assert job["strategy"]["fail-fast"] is False
    assert job["strategy"]["matrix"]["python-version"] == ["3.10", "3.12"]

    run_blocks = [step["run"] for step in job["steps"] if "run" in step]
    assert any(
        "pip install" in block
        and "requirements.lock" in block
        and "requirements-dev.txt" in block
        for block in run_blocks
    ), "CI must install from both requirements.lock and requirements-dev.txt"
    assert any("playwright install chromium" in block for block in run_blocks)
    assert any("pytest -c pytest-recorder.ini" in block for block in run_blocks)
    assert all(
        "github.event." not in block for block in run_blocks
    ), "CI run blocks must not interpolate untrusted github.event.* expressions"
