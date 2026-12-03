import pytest
from decimal import Decimal
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.auth import hash_api_key
from app.main import app
from app.models import Tenant, TenantApiKey


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=test_engine)

    def override_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.state.engine = test_engine
    app.state.test_session_factory = TestingSession
    app.state.prompt_rate_limiter = None
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setenv("ARK_MODE", "mock")
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    app.state.engine = None
    app.state.test_session_factory = None
    app.state.prompt_rate_limiter = None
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
