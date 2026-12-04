import pytest

from app.config import Settings


def test_public_demo_profile_allows_sqlite_but_forces_mock(monkeypatch):
    for name in (
        "APP_ENV", "DEPLOY_PROFILE", "DATABASE_URL", "ALLOWED_HOSTS",
        "ARK_MODE", "PROMPT_VISUAL_MODE", "PROMPT_TEXT_MODE",
        "PUBLISHER_MODE", "SESSION_COOKIE_SECURE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEPLOY_PROFILE", "public_demo")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./public-demo.db")
    monkeypatch.setenv("ALLOWED_HOSTS", "demo.onrender.com")
    settings = Settings.from_env()
    assert settings.deploy_profile == "public_demo"
    assert settings.database_url.startswith("sqlite")
    assert settings.ark_mode == "mock"
    assert settings.publisher_mode == "mock"


def test_public_demo_profile_allows_optin_ark_prompt_modes(monkeypatch):
    for name in (
        "APP_ENV", "DEPLOY_PROFILE", "DATABASE_URL", "ALLOWED_HOSTS",
        "ARK_MODE", "PROMPT_VISUAL_MODE", "PROMPT_TEXT_MODE",
        "PROMPT_TEXT_MODEL", "PROMPT_VISUAL_MODEL", "PUBLISHER_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEPLOY_PROFILE", "public_demo")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./public-demo.db")
    monkeypatch.setenv("ALLOWED_HOSTS", "demo.onrender.com")
    monkeypatch.setenv("PROMPT_TEXT_MODE", "ark")
    monkeypatch.setenv("PROMPT_VISUAL_MODE", "ark")
    monkeypatch.setenv("PROMPT_TEXT_MODEL", "doubao-seed-2-0-lite")
    monkeypatch.setenv("PROMPT_VISUAL_MODEL", "doubao-seed-1-8-251228")
    settings = Settings.from_env()
    assert settings.ark_mode == "mock"
    assert settings.publisher_mode == "mock"
    assert settings.prompt_text_mode == "ark"
    assert settings.prompt_visual_mode == "ark"


def test_public_demo_profile_rejects_live_mode(monkeypatch):
    for name in ("APP_ENV", "DEPLOY_PROFILE", "DATABASE_URL", "ALLOWED_HOSTS", "ARK_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEPLOY_PROFILE", "public_demo")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./public-demo.db")
    monkeypatch.setenv("ALLOWED_HOSTS", "demo.onrender.com")
    monkeypatch.setenv("ARK_MODE", "live")
    monkeypatch.setenv("ARK_API_KEY", "fake-test-key")
    with pytest.raises(ValueError, match="mock"):
        Settings.from_env()
