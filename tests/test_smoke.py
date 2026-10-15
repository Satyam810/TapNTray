def test_app_imports():
    from app.main import app

    assert app.title


async def test_health_returns_ok(client):
    resp = await client.get("/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_landing_page_is_served(client):
    resp = await client.get("/")

    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
