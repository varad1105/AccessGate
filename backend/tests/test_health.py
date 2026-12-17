from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_path_without_route_is_not_spa_fallback() -> None:
    response = client.get("/api/not-implemented")

    assert response.status_code == 404
