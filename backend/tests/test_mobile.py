"""Acceso desde el móvil: qué puede y qué no puede hacer otro equipo de la red."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app

CODE = "ABCDE-12345"
PHONE = ("192.168.1.40", 50000)


@pytest.fixture()
def lan_app(data_dir, monkeypatch):
    monkeypatch.setenv("ANIVERSE_LAN_TOKEN", CODE)
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 1)) as local:
        yield app, local


def test_phone_needs_the_code(lan_app):
    app, _ = lan_app
    phone = TestClient(app, client=PHONE)
    assert phone.get("/m").status_code == 200 and "AniVerse" in phone.get("/m").text
    assert phone.get("/api/health").status_code == 200
    assert phone.get("/api/shorts").status_code == 401
    assert phone.get("/api/shorts", headers={"Authorization": "Bearer MALO"}).status_code == 401
    assert phone.get("/api/shorts?token=").status_code == 401
    # Se acepta escrito a mano: minúsculas, espacios o sin guion.
    assert phone.get("/api/shorts", headers={"Authorization": "Bearer abcde 12345"}).status_code == 200
    assert phone.get("/api/episodes?token=ABCDE12345").status_code == 200


def test_phone_cannot_touch_the_pc(lan_app):
    app, _ = lan_app
    phone = TestClient(app, client=PHONE, headers={"Authorization": f"Bearer {CODE}"})
    for method, path in (
        ("POST", "/api/episodes/import"), ("DELETE", "/api/episodes/x"), ("DELETE", "/api/shorts/x"),
        ("PATCH", "/api/shorts/x"), ("GET", "/api/mobile/pairing"), ("GET", "/api/system/status"),
        ("PUT", "/api/shorts/config"), ("POST", "/api/models/x/download"), ("GET", "/docs"), ("GET", "/openapi.json"),
        ("GET", "/api/shorts/../system/status"), ("POST", "/api/shorts/x/preview"),
    ):
        assert phone.request(method, path).status_code == 403, (method, path)
    # Lo permitido llega a la ruta de verdad.
    assert phone.post("/api/shorts/x/export").status_code == 404
    assert phone.post("/api/episodes/x/auto-shorts", json={}).status_code == 404


def test_pc_keeps_full_access_and_sees_the_pairing(lan_app):
    _, local = lan_app
    data = local.get("/api/mobile/pairing").json()
    assert data["enabled"] and data["code"] == CODE
    assert not data["addresses"] or data["qr"].startswith("data:image/svg+xml")
    assert local.get("/api/system/status").status_code == 200


def test_disabled_by_default(client):
    assert client.get("/api/mobile/pairing").json()["enabled"] is False


def test_server_refuses_to_listen_on_the_network_without_code(data_dir, monkeypatch):
    import run

    monkeypatch.setenv("ANIVERSE_HOST", "0.0.0.0")
    get_settings.cache_clear()
    monkeypatch.setattr("sys.argv", ["run.py"])
    with pytest.raises(SystemExit, match="ANIVERSE_LAN_TOKEN"):
        run.main()


def test_every_package_has_the_same_version():
    import json
    import re
    from pathlib import Path

    from app import __version__

    root = Path(__file__).resolve().parents[2]
    versions = {json.loads((root / name / "package.json").read_text("utf-8"))["version"] for name in ("desktop", "frontend")}
    gradle = (root / "mobile" / "app" / "build.gradle").read_text("utf-8")
    versions.add(re.search(r'versionName "(.+?)"', gradle)[1])
    assert versions == {__version__}
    assert (root / "docs" / "releases" / f"v{__version__}.md").is_file()
