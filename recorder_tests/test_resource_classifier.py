"""Unit tests for resource_classifier sanitization (SAF-09) and schema validation (REC-14)."""

import mimetypes

import pytest

import models
from resource_classifier import (
    _sanitize_extension,
    determine_extension,
    sanitize_filename_component,
)


pytestmark = pytest.mark.unit


class TestSanitizeExtension:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (".png", ".png"),
            (".JPG", ".jpg"),
            (".woff2", ".woff2"),
            (".a", ".a"),
            (".123456789", ".123456789"),
        ],
    )
    def test_accepts_valid_extensions(self, raw: str, expected: str) -> None:
        assert _sanitize_extension(raw) == expected

    @pytest.mark.parametrize(
        "bad",
        [
            None,
            "",
            ".",
            "png",
            ".exe\r\n",
            ".EXE ",
            " .png",
            ".png\t",
            ".png\n",
            ".a b",
            ".php:stream",
            ".a/../b",
            ".a\\b",
            ".a/b",
            ".a;b",
            ".a*b",
            ".a<b>",
            ".a|b",
            ".png.",
            ".toolongextension",
            ".1234567890",
            ".png?v=1",
            ".png#frag",
        ],
    )
    def test_rejects_invalid_and_whitespace_extensions(self, bad) -> None:
        assert _sanitize_extension(bad) is None


class TestDetermineExtension:
    def test_explicit_mime_map_and_jpe_normalization(self, monkeypatch) -> None:
        assert determine_extension("http://x/a", "application/javascript; charset=utf-8", "other") == ".js"
        assert determine_extension("http://x/a", "image/webp", "other") == ".webp"

        monkeypatch.setattr(mimetypes, "guess_extension", lambda _m: ".jpe")
        assert determine_extension("http://x/a", "application/x-custom-jpe", "other") == ".jpg"

    @pytest.mark.parametrize(
        "quirky",
        [
            ".php:stream",
            ".a/../b",
            ".toolongextension",
            ".exe\r\n",
            ".EXE ",
            "",
            ".a\\b",
        ],
    )
    def test_rejects_quirky_mimetypes_guess_extension(self, monkeypatch, quirky: str) -> None:
        monkeypatch.setattr(mimetypes, "guess_extension", lambda _m: quirky)
        assert determine_extension("http://x/noext", "application/x-unknown-test", "other") == ".bin"
        assert determine_extension("http://x/noext", "application/x-unknown-test", "script") == ".js"

    def test_accepts_uppercase_alphanumeric_guessed_extension(self, monkeypatch) -> None:
        monkeypatch.setattr(mimetypes, "guess_extension", lambda _m: ".JPG")
        assert determine_extension("http://x/a", "application/x-custom-img", "other") == ".jpg"

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("http://example.com/file.PNG?token=1#hash", ".png"),
            ("http://example.com/file.data.woff2", ".woff2"),
            ("http://example.com/file.bad:ads", ".bin"),
            ("http://example.com/file.bad;x", ".bad"),
            ("http://example.com/file.bad%5Cevil", ".bin"),
            ("http://example.com/file.bad%20", ".bin"),
            ("http://example.com/file.bad%0d%0a", ".bin"),
            ("http://example.com/file.bad\r\n", ".bad"),
            ("http://example.com/file.toolongextension", ".bin"),
            ("http://example.com/file.", ".bin"),
            ("http://example.com/noext", ".bin"),
        ],
    )
    def test_url_suffix_allowlist_and_fallback(self, url: str, expected: str) -> None:
        assert determine_extension(url, "", "other") == expected

    def test_url_suffix_falls_through_to_resource_type(self) -> None:
        assert determine_extension("http://example.com/file.bad:ads", "", "image") == ".png"
        assert determine_extension("http://example.com/file.bad:ads", "", "stylesheet") == ".css"

    def test_url_backslash_and_control_char_rejected(self) -> None:
        assert determine_extension("http://example.com/a.e\\x", "", "other") == ".bin"
        assert determine_extension("http://example.com/a.e\x00x", "", "other") == ".bin"


class TestSanitizeFilenameComponent:
    @pytest.mark.parametrize(
        "reserved",
        ["CON", "PRN", "AUX", "NUL"]
        + [f"COM{i}" for i in range(1, 10)]
        + [f"LPT{i}" for i in range(1, 10)],
    )
    def test_prefixes_windows_reserved_names(self, reserved: str) -> None:
        assert sanitize_filename_component(reserved) == f"_{reserved}"
        assert sanitize_filename_component(reserved.lower()) == f"_{reserved.lower()}"
        assert sanitize_filename_component(f"{reserved}.txt") == f"_{reserved}.txt"
        assert sanitize_filename_component(f"{reserved.lower()}.tar.gz") == f"_{reserved.lower()}.tar.gz"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("CON.txt", "_CON.txt"),
            ("nul", "_nul"),
            ("a:b", "a_b"),
            ("..", "item"),
            (".", "item"),
            ("", "item"),
            ("   ...   ", "item"),
            ("foo... ", "foo"),
            ("../escape/name", "_escape_name"),
            ("a\\b/c:d*e<f>g|h", "a_b_c_d_e_f_g_h"),
            ("CON. ", "_CON"),
        ],
    )
    def test_sanitizes_separators_ads_dots_and_fallback(self, raw: str, expected: str) -> None:
        assert sanitize_filename_component(raw) == expected

    def test_custom_fallback_and_max_len(self) -> None:
        assert sanitize_filename_component("..", fallback="req") == "req"
        long_val = "a" * 120
        assert len(sanitize_filename_component(long_val, max_len=40)) == 40
        assert len(sanitize_filename_component(long_val)) == 80
        # Truncation landing on trailing dots must not leave trailing dots
        assert sanitize_filename_component("a" * 79 + ".txt", max_len=80) == "a" * 79
        assert sanitize_filename_component("a" * 78 + "...txt", max_len=80) == "a" * 78
        assert sanitize_filename_component("a" * 79 + "_txt", max_len=80) == "a" * 79 + "_"


class TestValidateSchemaVersion:
    def test_missing_returns_v1_with_warning(self) -> None:
        ver, warning = models.validate_schema_version({})
        assert ver == 1
        assert warning is not None and "schema_version=1" in warning

    def test_none_returns_v1_with_warning(self) -> None:
        ver, warning = models.validate_schema_version({"schema_version": None})
        assert ver == 1
        assert warning is not None

    @pytest.mark.parametrize("valid", [1, 2, 3])
    def test_supported_versions(self, valid: int) -> None:
        assert models.validate_schema_version({"schema_version": valid}) == (valid, None)

    @pytest.mark.parametrize("invalid", [True, False, "2", "1", "3", 0, -1, 4, 99, 2.0, 2.5, [], {}])
    def test_rejects_invalid_versions(self, invalid) -> None:
        with pytest.raises(ValueError):
            models.validate_schema_version({"schema_version": invalid})
