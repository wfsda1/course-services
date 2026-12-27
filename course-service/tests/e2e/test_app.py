from fastapi.testclient import TestClient


def test_service_info(app_client: TestClient) -> None:
    response = app_client.get("/service")
    assert response.status_code == 200
    assert response.json() == {"healthy": True}
    assert "X-Request-ID" in response.headers


def test_not_found_error_format(app_client: TestClient) -> None:
    response = app_client.get("/")
    assert response.status_code == 404
    data = response.json()
    assert data["error"]["status"] == 404
    assert data["error"]["path"] == "/"
    assert "request_id" in data["error"]


def test_get_openapi(app_client: TestClient) -> None:
    response = app_client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json().get("openapi") == "3.1.0"


def test_get_swagger(app_client: TestClient) -> None:
    response = app_client.get("/docs")
    assert response.status_code == 200
    assert "<!DOCTYPE html>" in response.text
