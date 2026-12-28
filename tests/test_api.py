import pytest
from fastapi.testclient import TestClient
from gateway.main import app


@pytest.fixture
def client(monkeypatch):
    for name in ("PRIMARY_URL", "SECONDARY_URL"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as c:
        yield c


def send(c, text="hello", stream=False):
    return c.post(
        "/v1/chat/completions",
        json={
            "model": "default-chat",
            "messages": [{"role": "user", "content": text}],
            "stream": stream,
        },
    )


def test_route(client):
    assert send(client).json()["choices"][0]["message"]["content"].endswith("hello")
    assert send(client, "/fail").headers["x-provider"] == "secondary"
    assert send(client, "/invalid").status_code == 400
    assert send(client, "/outage").status_code == 503


def test_stream(client):
    assert "[DONE]" in send(client, "hello", True).text
    partial = send(client, "/interrupt", True)
    assert "interrupted" in partial.text and "[DONE]" not in partial.text
    assert partial.headers["x-provider"] == "primary"


def test_validation(client):
    assert send(client, "").status_code == 422
