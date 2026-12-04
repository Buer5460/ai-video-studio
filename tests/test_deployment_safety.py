import pytest

from app.config import Settings


def test_production_requires_postgres_secure_cookie_and_allowed_hosts(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./unsafe.db")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("ALLOWED_HOSTS", "example.com")
    with pytest.raises(ValueError, match="PostgreSQL"):
        Settings.from_env()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@db:5432/db")
    monkeypatch.setenv("ALLOWED_HOSTS", "")
    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        Settings.from_env()

    monkeypatch.setenv("ALLOWED_HOSTS", "example.com")
    settings = Settings.from_env()
    assert settings.session_cookie_secure is True
    assert settings.allowed_hosts == ("example.com",)
    assert settings.ark_mode == "mock"
    assert settings.prompt_text_mode == "mock"
    assert settings.publisher_mode == "mock"


def test_default_modes_are_safe_without_any_paid_credentials(monkeypatch):
    for name in (
        "APP_ENV", "DATABASE_URL", "ALLOWED_HOSTS", "ARK_MODE",
        "PROMPT_VISUAL_MODE", "PROMPT_TEXT_MODE", "PUBLISHER_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings.from_env()
    assert settings.app_env == "development"
    assert settings.ark_mode == "mock"
    assert settings.prompt_visual_mode == "mock"
    assert settings.prompt_text_mode == "mock"
    assert settings.publisher_mode == "mock"


def test_oversized_request_body_is_rejected(client):
    response = client.post(
        "/api/v1/prompt/enhance",
        headers={"Content-Length": "999999999"},
        json={"raw_prompt": "x" * 100},
    )
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "request_body_too_large"


def test_security_headers_present(client):
    response = client.get("/health")
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert response.headers.get("Referrer-Policy") == "no-referrer"
