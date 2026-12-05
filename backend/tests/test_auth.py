import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_auth
from core import auth
from core.auth_middleware import AuthMiddleware


class AuthRoutesTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.state_file = self.root / "state" / "auth.json"
        self.vault = self.root / "assets"
        self.vault.mkdir()
        self.state_patch = patch.object(auth, "AUTH_STATE_FILE", self.state_file)
        self.vault_patch = patch.object(auth, "AUTH_VAULT_DIR", self.vault)
        self.state_patch.start()
        self.vault_patch.start()
        self.env_patch = patch.dict(os.environ, {"AI_MOVIE_STUDIO_AUTH": "1"}, clear=False)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(self.state_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)

        app = FastAPI()
        app.add_middleware(AuthMiddleware)
        app.include_router(routes_auth.router, prefix="/api")

        @app.get("/api/projects/film/read")
        async def read_project():
            return {"ok": True}

        @app.post("/api/projects/film/write")
        async def write_project():
            return {"ok": True}

        @app.post("/api/generate/film")
        async def generate_project():
            return {"ok": True}

        @app.post("/api/shots/frame")
        async def generate_frame(payload: dict):
            return payload

        @app.post("/api/export/film")
        async def export_project():
            return {"ok": True}

        self.client = TestClient(app)

    def test_bootstrap_login_cookie_and_password_hashing(self):
        status = self.client.get("/api/auth/status")
        self.assertEqual(status.status_code, 200, status.text)
        self.assertTrue(status.json()["enabled"])
        self.assertTrue(status.json()["bootstrap_required"])

        denied = self.client.get("/api/projects/film/read")
        self.assertEqual(denied.status_code, 401, denied.text)

        bootstrapped = self.client.post("/api/auth/bootstrap", json={
            "username": "owner", "password": "correct horse battery", "email": "owner@example.com",
        })
        self.assertEqual(bootstrapped.status_code, 200, bootstrapped.text)
        token = bootstrapped.json()["token"]
        self.assertTrue(token)
        self.assertEqual(bootstrapped.json()["user"]["role"], "admin")
        stored = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertNotIn("correct horse battery", self.state_file.read_text(encoding="utf-8"))
        self.assertTrue(stored["users"][0]["password_hash"].startswith("pbkdf2_sha256$"))

        me = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(me.status_code, 200, me.text)
        self.assertEqual(me.json()["user"]["username"], "owner")

        duplicate = self.client.post("/api/auth/bootstrap", json={
            "username": "second", "password": "another password",
        })
        self.assertEqual(duplicate.status_code, 409, duplicate.text)

        logout = self.client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(logout.status_code, 200, logout.text)
        self.assertEqual(self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code, 401)

        login = self.client.post("/api/auth/login", json={
            "identifier": "owner", "password": "correct horse battery",
        })
        self.assertEqual(login.status_code, 200, login.text)

    def test_project_roles_gate_read_edit_generate_and_export(self):
        owner = self.client.post("/api/auth/bootstrap", json={
            "username": "owner", "password": "owner password 123",
        }).json()
        owner_token = owner["token"]
        owner_member = self.client.post("/api/projects/film/members", headers={"Authorization": f"Bearer {owner_token}"}, json={
            "username": "owner", "role": "owner",
        })
        self.assertEqual(owner_member.status_code, 200, owner_member.text)
        created = self.client.post("/api/auth/users", headers={"Authorization": f"Bearer {owner_token}"}, json={
            "username": "viewer", "password": "viewer password 123",
        })
        self.assertEqual(created.status_code, 200, created.text)
        viewer_id = created.json()["user"]["id"]

        member = self.client.post("/api/projects/film/members", headers={"Authorization": f"Bearer {owner_token}"}, json={
            "username": "viewer", "role": "viewer",
        })
        self.assertEqual(member.status_code, 200, member.text)
        self.assertEqual(member.json()["member"]["role"], "viewer")

        login = self.client.post("/api/auth/login", json={
            "identifier": "viewer", "password": "viewer password 123",
        })
        self.assertEqual(login.status_code, 200, login.text)
        viewer_token = login.json()["token"]
        headers = {"Authorization": f"Bearer {viewer_token}"}
        self.assertEqual(self.client.get("/api/projects/film/read", headers=headers).status_code, 200)
        self.assertEqual(self.client.post("/api/projects/film/write", headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/generate/film?project_id=film", headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/shots/frame", headers=headers, json={"project_id": "film"}).status_code, 403)
        self.assertEqual(self.client.post("/api/export/film", headers=headers).status_code, 403)

        promoted = self.client.put(
            f"/api/projects/film/members/{viewer_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"role": "editor"},
        )
        self.assertEqual(promoted.status_code, 200, promoted.text)
        self.assertEqual(self.client.post("/api/projects/film/write", headers=headers).status_code, 200)
        self.assertEqual(self.client.post("/api/generate/film?project_id=film", headers=headers).status_code, 200)
        frame = self.client.post("/api/shots/frame", headers=headers, json={"project_id": "film"})
        self.assertEqual(frame.status_code, 200, frame.text)
        self.assertEqual(frame.json()["project_id"], "film")
        self.assertEqual(self.client.post("/api/export/film", headers=headers).status_code, 200)

        sole_owner = self.client.put(
            f"/api/projects/film/members/{owner['user']['id']}",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"role": "viewer"},
        )
        self.assertEqual(sole_owner.status_code, 422, sole_owner.text)

    def test_auth_disabled_keeps_legacy_single_user_access(self):
        with patch.dict(os.environ, {"AI_MOVIE_STUDIO_AUTH": "0"}, clear=False):
            response = self.client.get("/api/projects/film/read")
        self.assertEqual(response.status_code, 200, response.text)


if __name__ == "__main__":
    unittest.main()
