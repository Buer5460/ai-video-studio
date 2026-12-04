import pytest
from decimal import Decimal
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.auth import hash_api_key
from app.main import app
from app.models import Tenant, TenantApiKey, TenantMember, User
from app.security.passwords import hash_password


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=test_engine)
    seed_db = TestingSession()
    seed_db.add(Tenant(id="tenant-test", name="Test Tenant"))
    seed_db.add(
        User(
            id="user-test",
            email="tester@example.test",
            password_hash=hash_password("LocalTestPassword123!"),
            status="active",
        )
    )
    seed_db.add(
        TenantMember(
            tenant_id="tenant-test",
            user_id="user-test",
            role="owner",
            status="active",
        )
    )
    seed_db.commit()
    seed_db.close()

    def override_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.state.engine = test_engine
    app.state.test_session_factory = TestingSession
    app.state.prompt_rate_limiter = None
    app.state.login_rate_limiter = None
    app.state.global_rate_limiter = None
    app.state.ark_provider = None
    app.state.provider_factory = None
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setenv("ARK_MODE", "mock")
    with TestClient(app) as test_client:
        login = test_client.post(
            "/api/v1/auth/session",
            json={
                "email": "tester@example.test",
                "tenant_id": "tenant-test",
                "password": "LocalTestPassword123!",
            },
        )
        assert login.status_code == 200
        test_client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})
        yield test_client
    app.dependency_overrides.clear()
    app.state.engine = None
    app.state.test_session_factory = None
    app.state.prompt_rate_limiter = None
    app.state.login_rate_limiter = None
    app.state.global_rate_limiter = None
    app.state.ark_provider = None
    test_engine.dispose()


@pytest.fixture
def project(client):
    response = client.post(
        "/api/v1/projects",
        json={
            "tenant_id": "tenant-test",
            "project_id": "project-test",
            "name": "Test Project",
            "budget_limit_cny": "100.00",
        },
    )
    assert response.status_code == 201
    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        tenant.available_credit_cny = Decimal("100.00")
        db.commit()
    finally:
        db.close()
    return response.json()


@pytest.fixture
def prompt_api_token(client, project):
    token = "local-test-prompt-token-not-a-real-secret-0001"
    db = app.state.test_session_factory()
    try:
        db.add(
            TenantApiKey(
                id="api-key-test-1",
                tenant_id="tenant-test",
                key_hash=hash_api_key(token),
                label="test-only",
                scopes=["prompt:enhance", "prompt:analyze"],
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()
    return token
