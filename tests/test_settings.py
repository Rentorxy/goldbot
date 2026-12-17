import os

from fastapi.testclient import TestClient

from goldbot import settings


def test_save_and_mask(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    monkeypatch.setattr(settings, "ENV_PATH", p)
    for k in ("RSTOCKSTRADER_TOKEN", "RSTOCKSTRADER_TICKER"):
        monkeypatch.delenv(k, raising=False)
    settings.save({"RSTOCKSTRADER_TOKEN": "abcdefgh12345678", "RSTOCKSTRADER_TICKER": "XAUUSD", "EVIL": "x"}, p)
    assert settings.read_env(p)["RSTOCKSTRADER_TOKEN"] == "abcdefgh12345678"
    assert "EVIL" not in settings.read_env(p)
    view = {f["key"]: f for f in settings.public_view()}
    assert view["RSTOCKSTRADER_TOKEN"]["value"] == "" and view["RSTOCKSTRADER_TOKEN"]["hint"].endswith("5678")
    settings.save({"RSTOCKSTRADER_TOKEN": ""}, p)  # prázdne = ponechať
    assert settings.read_env(p)["RSTOCKSTRADER_TOKEN"] == "abcdefgh12345678"
    settings.save({"RSTOCKSTRADER_TOKEN": "-"}, p)  # "-" = vymazať
    assert settings.read_env(p)["RSTOCKSTRADER_TOKEN"] == "" and "RSTOCKSTRADER_TOKEN" not in os.environ


def test_settings_api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(settings.save, "__defaults__", (tmp_path / ".env",))
    monkeypatch.setattr(settings.read_env, "__defaults__", (tmp_path / ".env",))
    from goldbot.server import app
    c = TestClient(app)
    r = c.post("/api/settings", json={"MT5_SERVER": "RoboForex-Demo2", "MT5_PASSWORD": "tajne123"})
    assert r.status_code == 200
    f = {x["key"]: x for x in r.json()["fields"]}
    assert f["MT5_SERVER"]["value"] == "RoboForex-Demo2"
    assert f["MT5_PASSWORD"]["value"] == "" and f["MT5_PASSWORD"]["set"]
    assert "tajne123" not in r.text
    assert c.get("/").status_code == 200
