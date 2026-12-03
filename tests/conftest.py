import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.main import app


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
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setenv("ARK_MODE", "mock")
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    app.state.engine = None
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
    return response.json()
