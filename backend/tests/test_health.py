from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_routes_return_ok() -> None:
    responses = [client.get(path) for path in ("/health", "/api/health")]

    for response in responses:
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_api_path_without_route_is_not_spa_fallback() -> None:
    response = client.get("/api/not-implemented")

    assert response.status_code == 404
