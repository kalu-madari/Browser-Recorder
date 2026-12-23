"""Repository-level quality gates for Phase 5 (TST-01, SAF-10, SAF-11, DOC-01..04)."""

import configparser
from pathlib import Path
import re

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


STORAGE_ARTIFACTS = (
    "manifest.jsonl",
    "network_log.txt",
    "session.json",
    "resources/",
    "request_bodies/",
    "dom.jsonl",
    "dom/",
    "navigation.jsonl",
    "navigation_log.txt",
    "interaction.jsonl",
    "interaction_log.txt",
    "mutations.jsonl",
    "websocket.jsonl",
    "websocket_log.txt",
    "websocket/",
    "downloads.jsonl",
    "downloads/",
)


@pytest.mark.unit
def test_docs_replay_flags_and_exit_codes() -> None:
    """Confirm README.md and SKILL.md document accurate CLI flags and exit codes (DOC-01)."""
    obsolete_flag = "--no" + "-strict"
    for name in ("README.md", "SKILL.md"):
        text = _read_lf_text(REPO_ROOT / name)
        assert obsolete_flag not in text, f"{name} must not mention obsolete {obsolete_flag}"
        for token in (
            "--non-strict",
            "--log-level",
            "--main-chrome",
            "PARTIAL",
            "PASS",
            "FAIL",
        ):
            assert token in text, f"{name} missing {token!r}"
        for code in ("`0`", "`1`", "`2`", "`3`"):
            assert code in text, f"{name} missing exit code {code}"


@pytest.mark.unit
def test_docs_storage_artifacts_and_gui_honesty() -> None:
    """Confirm docs list exact storage.py filenames and drop false GUI claims (DOC-02)."""
    for name in ("README.md", "SKILL.md"):
        text = _read_lf_text(REPO_ROOT / name)
        for artifact in STORAGE_ARTIFACTS:
            assert artifact in text, f"{name} missing storage artifact {artifact!r}"
        assert not re.search(r"\bmanifest\.json\b", text), f"{name} must not reference manifest.json"
        assert not re.search(r"(?<!request_)bodies/", text), f"{name} must not reference bare bodies/"
        assert "dom_snapshots/" not in text, f"{name} must not reference dom_snapshots/"
        assert "interactions.jsonl" not in text, f"{name} must not reference interactions.jsonl"
        assert "replay launcher" not in text.lower(), f"{name} must not claim a GUI replay launcher"


@pytest.mark.unit
def test_docs_script_run_only_and_policy() -> None:
    """Confirm docs state script-run-only boundary, testing workflow, and Phase 4 limits (DOC-04)."""
    for name in ("README.md", "SKILL.md"):
        text = _read_lf_text(REPO_ROOT / name)
        for token in (
            "script-run-only",
            "pyproject.toml",
            "gcode",
            "requirements.lock",
            "requirements-dev.txt",
            "pytest -c pytest-recorder.ini",
            "open",
            "closed",
            "no_defaults=True",
            "full unredacted capture",
        ):
            assert token.lower() in text.lower(), f"{name} missing {token!r}"


@pytest.mark.unit
def test_cookie_editor_gpl3_provenance() -> None:
    """Confirm vendored Cookie-Editor carries verbatim GPL-3.0 LICENSE, NOTICE, and PROVENANCE.md (DOC-03)."""
    base = REPO_ROOT / "extensions" / "cookie-editor"
    license_text = _read_lf_text(base / "LICENSE")
    notice_text = _read_lf_text(base / "NOTICE")
    provenance_text = _read_lf_text(base / "PROVENANCE.md")

    assert len(license_text) >= 30_000, f"GPL-3.0 LICENSE unexpectedly short: {len(license_text)}"
    for marker in (
        "GNU GENERAL PUBLIC LICENSE",
        "Version 3, 29 June 2007",
        "END OF TERMS AND CONDITIONS",
    ):
        assert marker in license_text, f"LICENSE missing {marker!r}"

    for doc_name, doc_text in (("NOTICE", notice_text), ("PROVENANCE.md", provenance_text)):
        for required in (
            "Moustachauve",
            "1.13.0",
            "v1.13.0",
            "GPL-3.0-only",
            "https://github.com/Moustachauve/cookie-editor",
        ):
            assert required in doc_text, f"{doc_name} missing {required!r}"

    readme_text = _read_lf_text(REPO_ROOT / "README.md")
    for ref in (
        "GPL-3.0-only",
        "extensions/cookie-editor/LICENSE",
        "extensions/cookie-editor/NOTICE",
        "extensions/cookie-editor/PROVENANCE.md",
    ):
        assert ref in readme_text, f"README.md missing Cookie-Editor reference {ref!r}"
