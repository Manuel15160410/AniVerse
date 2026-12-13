"""Pruebas del CRUD de proyectos."""

from __future__ import annotations


def test_create_and_list_projects(client) -> None:
    created = client.post(
        "/api/projects",
        json={"name": "Sword Story", "description": "Temporada 1"},
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["name"] == "Sword Story"
    assert project["episode_count"] == 0

    listing = client.get("/api/projects")
    assert listing.status_code == 200
    page = listing.json()
    assert page["total"] == 1
    assert page["items"][0]["id"] == project["id"]


def test_project_name_cannot_be_empty(client) -> None:
    response = client.post("/api/projects", json={"name": "   "})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_project_extra_fields_rejected(client) -> None:
    response = client.post("/api/projects", json={"name": "X", "telemetry": True})
    assert response.status_code == 422


def test_get_update_delete_project(client) -> None:
    created = client.post("/api/projects", json={"name": "Proyecto A"}).json()

    fetched = client.get(f"/api/projects/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Proyecto A"

    updated = client.patch(
        f"/api/projects/{created['id']}",
        json={"name": "Proyecto A (remaster)", "description": "nueva nota"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Proyecto A (remaster)"
    assert updated.json()["description"] == "nueva nota"

    deleted = client.delete(f"/api/projects/{created['id']}")
    assert deleted.status_code == 204

    missing = client.get(f"/api/projects/{created['id']}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "project_not_found"


def test_unknown_project_returns_error_envelope(client) -> None:
    response = client.get("/api/projects/no-existe")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "project_not_found"
