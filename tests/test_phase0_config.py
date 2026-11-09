"""Phase 0: configuration comes only from env vars + config/business.json."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from backend import config
from backend.tools import service_area_tool

ROOT = Path(__file__).resolve().parent.parent


def test_business_config_loads_with_existing_values():
    biz = config.business()
    assert biz["business_name"]
    # Kept from the pre-Phase-0 code (calendar technicians, service ZIPs/cities).
    assert biz["technicians"] == ["Mike", "Sarah", "Carlos"]
    assert {"75201", "75202", "75240"} <= set(biz["service_zips"])
    assert set(biz["service_cities"]) == {"Plano", "Frisco", "Richardson"}


def test_missing_business_keys_fail_fast(tmp_path):
    bad = tmp_path / "business.json"
    bad.write_text(json.dumps({"business_name": "X"}), encoding="utf-8")
    with pytest.raises(config.ConfigError, match="missing keys"):
        config.load_business(bad)


def test_public_business_has_no_secrets():
    pub = config.public_business()
    assert set(pub) == {"business_name", "tagline", "location", "timezone"}


@pytest.mark.parametrize(
    "address, expected",
    [
        ("4521 Oak Lane Dallas 75201", True),
        ("8812 Maple Dr, Richardson TX 75080", True),
        ("12 Elm St, Plano TX", True),
        ("100 Main St, Fort Worth TX 76102", False),
        ("123 Main St, Houston TX 77001", False),
        ("", False),
    ],
)
def test_service_area_reads_config(address, expected):
    assert service_area_tool.is_in_service_area(address) is expected


def _source_files():
    for folder in ("backend", "frontend", "tests", "scripts"):
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and path.suffix in {".py", ".js", ".html", ".css", ".json", ".md"}:
                yield path
    for name in ("README.md", "run.sh", ".env.example", "requirements.txt"):
        if (ROOT / name).exists():
            yield ROOT / name


def test_no_business_name_hardcoded_outside_config_and_kb():
    # The business name may only appear in config/business.json and the
    # knowledge base (content). scripts/build_report.py builds the archived
    # course report and is out of scope.
    allowed = {
        ROOT / "backend" / "data" / "knowledge_base.json",
        ROOT / "scripts" / "build_report.py",
        Path(__file__).resolve(),
    }
    name = config.business()["business_name"]
    offenders = [
        str(p.relative_to(ROOT))
        for p in _source_files()
        if p.resolve() not in allowed and name.lower() in p.read_text(encoding="utf-8", errors="ignore").lower()
    ]
    assert offenders == []


SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),          # Groq
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),          # OpenAI-style
    re.compile(r"\bAC[0-9a-f]{32}\b"),             # Twilio account SID
    re.compile(r"\bEAA[A-Za-z0-9]{30,}"),          # Meta / WhatsApp token
]


def test_no_api_keys_in_repo_files():
    hits = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                hits.append(f"{path.relative_to(ROOT)}: {pattern.pattern}")
    assert hits == []


def test_env_example_lists_every_documented_variable():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for var in (
        "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "LLM_FALLBACK_MODEL",
        "NOTIFY_PROVIDER", "OWNER_ALERT_TO", "DEMO_MODE", "DEMO_RECIPIENT",
        "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER",
        "WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "ADMIN_PASSWORD", "DATABASE_PATH",
    ):
        assert re.search(rf"^{var}=", text, re.M), var


def test_env_file_is_gitignored():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines


def test_no_backend_dropdown_or_theme_toggle_in_ui():
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    assert 'id="backend"' not in html and "n8n" not in html.lower()
    assert "theme-toggle" not in html and "setupTheme" not in js
    assert "n8n" not in js.lower() and "5678" not in js
