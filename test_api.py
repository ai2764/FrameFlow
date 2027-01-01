"""Round-trip the loopback API with temporary projects and synthetic media."""

import asyncio
import io
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import requests
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestServer
from PIL import Image

import config
import film
import managed_tela
import preview
import server
import timeline
import weights


class EditorAPI(AioHTTPTestCase):
    async def get_application(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.multiple(config, DATA=root / "data", FILE=root / "local.json", IMAGE_LAB=False)
        )
        self.enterContext(patch.object(managed_tela, "supported", return_value=False))
        self.enterContext(patch.object(server, "JOBS", {}))
        self.enterContext(patch.dict(os.environ, FRAMEFLOW_KEY_ORIGIN="", NO_PROXY="*"))
        return server.create_app()

    async def post(self, path, data, status=200):
        res = await self.client.post("/api/" + path, headers={"X-FrameFlow": "1"}, json=data)
        self.assertEqual(res.status, status, await res.text())
        result = await res.json()
        if status >= 400:
            self.assertTrue(result["error"])
        return result

    async def project(self):
        self.pid = (await self.post("projects", {}))["id"]
        self.path = "project/" + self.pid
        self.media = "/api/media/" + self.pid + "/"
        return (await self.read())["state"]

    async def read(self):
        return await (await self.client.get("/api/" + self.path)).json()

    async def run_job(self, action, state):
        await self.post(self.path + "/" + action, {"revision": state["revision"], "index": 0})
        async with asyncio.timeout(10):
            while True:
                data = await self.read()
                self.assertIn("job", data)
                if not data["job"]["busy"]:
                    self.assertFalse(data["job"].get("error"), data["job"])
                    self.assertEqual(data["job"]["action"], action)
                    return data["state"]
                await asyncio.sleep(0.01)

    async def upload(self, state, name="01_Lake.png", kind="keys"):
        data = io.BytesIO()
        Image.new("RGB", (400, 200), "navy").save(data, "PNG")
        res = await self.client.post(
            "/api/" + self.path + "/upload",
            headers={"X-FrameFlow": "1"},
            params={"name": name, "kind": kind, "revision": state["revision"]},
            data=data.getvalue(),
        )
        self.assertEqual(res.status, 200)
        return await res.json()

    @staticmethod
    def shot(*keys):
        return {
            "id": timeline.uid(),
            "keys": list(keys),
            "refs": [],
            "frames": 90,
            "camera": "Pan",
            "opening": "Start",
            "middle": "Sweep",
            "ending": "Stop",
            "sound": "Waves",
        }

    async def test_static_assets_and_request_boundaries(self):
        for path, mime in [
            ("/", "text/html"),
            ("/api/studio/studio.css", "text/css"),
            ("/api/studio/studio.js", "text/javascript"),
        ]:
            res = await self.client.get(path)
            self.assertEqual(res.content_type, mime)
            self.assertTrue(await res.read())
            self.assertEqual(res.headers["Cache-Control"], "no-store")
        self.assertEqual((await self.client.get("/api/studio/server.py")).status, 404)
        res = await self.client.get("/api/projects", headers={"Host": "example.invalid"})
        self.assertEqual(res.status, 403)
        res = await self.client.post(
            "/api/projects",
            json={},
            headers={"X-FrameFlow": "1", "Origin": "https://example.invalid"},
        )
        self.assertEqual(res.status, 403)
        self.assertEqual((await (await self.client.get("/api/projects")).json())["projects"], [])
        for pid in ("invalid", timeline.uid()):
            self.assertEqual((await self.client.get("/api/project/" + pid)).status, 400)

    async def test_edit_shared_boundary_and_prompt_timing(self):
        state = await self.project()
        for name in ("01_Lake.png", "02_Boat.png", "03_Waves.png", "04_Dock.png"):
            state = await self.upload(state, name)
        a, b, c, d = (r["id"] for r in state["assets"])
        res = await self.client.get(self.media + a + "?thumb")
        self.assertEqual(res.content_type, "image/jpeg")
        with Image.open(io.BytesIO(await res.read())) as image:
            self.assertEqual(image.size, (384, 192))
        state["shots"] = [self.shot(a, b), self.shot(b, d)]
        state = await self.post(self.path + "/save", state)
        second = state["shots"][1]
        second.update(keys=[b, c, d], frames=107, motion_from=state["shots"][0]["id"])
        state = await self.post(self.path + "/save", state)
        self.assertEqual((await self.read())["state"]["shots"][1], second)
        params = {"revision": state["revision"], "index": 1}
        prompt = (await self.post(self.path + "/prompt", params))["prompt"]
        self.assertIn("exact first frame", prompt["subject_definitions"])
        self.assertIn("<Picture 2> Sweep", prompt["detailed_description"])
        self.assertIn("4.46s Stop", prompt["detailed_description"])
        self.assertNotIn("Boat", prompt["summary"])
        state["shots"][1].pop("motion_from")
        state["shots"][1]["keys"].remove(b)
        state = await self.post(self.path + "/save", state)
        params["revision"] = state["revision"]
        prompt = (await self.post(self.path + "/prompt", params))["prompt"]
        self.assertNotIn("exact first frame", prompt["subject_definitions"])
        self.assertEqual(state["shots"][0]["keys"], [a, b])

    async def test_invalid_edits_are_atomic_and_removed_assets_can_be_restored(self):
        state = await self.upload(await self.project())
        key = state["assets"][0]["id"]
        shot = self.shot(key)
        for bad in [
            {"id": "invalid"},
            {"frames": 23},
            {"keys": []},
            {"keys": [key, key]},
            {"motion_from": timeline.uid()},
            {"keys": [timeline.uid()]},
            {"sound": "<tag>"},
        ]:
            await self.post(self.path + "/save", dict(state, shots=[dict(shot, **bad)]), 400)
        await self.post(self.path + "/save", dict(state, shots=[shot, shot]), 400)
        await self.post(self.path + "/save", dict(state, assets=state["assets"] * 2), 400)
        self.assertEqual((await self.read())["state"]["revision"], state["revision"])
        removed = await self.post(self.path + "/save", dict(state, assets=[]))
        self.assertEqual((await self.client.get(self.media + key)).status, 404)
        state["revision"] = removed["revision"]
        state["assets"][0]["file"] = "untrusted.png"
        restored = await self.post(self.path + "/save", state)
        self.assertEqual(restored["assets"][0]["file"], key + ".source.png")
        self.assertEqual((await self.client.get(self.media + key)).content_type, "image/png")

    async def test_render_guard_and_stop(self):
        state = await self.upload(await self.project())
        state["shots"] = [dict(self.shot(state["assets"][0]["id"]), middle="")]
        state = await self.post(self.path + "/save", state)
        params = {"revision": state["revision"], "index": 0}
        for action in ("render", "render-shot", "prompt", "keyframe"):
            await self.post(self.path + "/" + action, params, 400)
        for action in ("direct", "prompt", "render-shot", "use-take"):
            await self.post(self.path + "/" + action, dict(params, index=-1), 400)
        server.JOBS[self.pid] = {"busy": True}
        await self.post(self.path + "/save", state, 400)
        response = await self.post(self.path + "/stop", params)
        self.assertTrue(response["stop"])
        self.assertTrue((await self.read())["job"]["stop"])

    async def test_switch_take_hides_old_film_and_unselected_media(self):
        state = await self.upload(await self.project())
        shot = self.shot(state["assets"][0]["id"])
        state["shots"] = [shot]
        await self.post(self.path + "/save", state)
        state = server.read(self.pid)
        out = server.paths(self.pid)[1]
        first, second = "a" * 28, "b" * 28
        for key in [first, second]:
            path = preview.take_path(out, key)
            path.parent.mkdir(parents=True)
            path.write_bytes(key.encode())
            preview.promote(out, state, 0, key)
        (out / "Film-704p.mp4").write_bytes(b"assembled")
        state["film"] = True
        server.save(self.pid, state)
        self.assertEqual(await (await self.client.get(self.media + "film")).read(), b"assembled")
        params = {"revision": state["revision"], "index": 0}
        await self.post(self.path + "/use-take", dict(params, key="c" * 28), 400)
        updated = await self.post(self.path + "/use-take", dict(params, key=first))
        self.assertFalse(updated["film"])
        self.assertEqual(updated["takes"][shot["id"]]["current"], first)
        for name in ("film", "take-" + second):
            self.assertEqual((await self.client.get(self.media + name)).status, 404)
        res = await self.client.get(self.media + "take-" + first)
        self.assertEqual(await res.read(), first.encode())

    async def test_bundled_settings_and_weight_operations(self):
        root = str(config.DATA / "models")
        await self.post("tela/weights/check", {"path": root}, 400)
        cfg = {"tela_mode": "bundled", "tela_models": root}
        await self.post("connections/save", cfg, 400)
        with (
            patch.object(managed_tela, "supported", return_value=True),
            patch.object(managed_tela, "engine") as engine,
            patch.object(managed_tela, "browse", return_value=root),
            patch.object(weights, "downloads", weights.Downloads()),
        ):
            self.assertEqual((await self.post("tela/browse", {}))["path"], root)
            report = await self.post("tela/weights/check", {"path": root})
            self.assertEqual(len(report["files"]), len(weights.WEIGHTS))
            self.assertTrue(all(row["state"] == "Missing" for row in report["files"]))
            await self.post("tela/weights/unknown", {"path": root}, 400)
            await self.post("connections/save", cfg)
            engine.ensure.assert_called_once_with(root, config.DATA)
            await self.post("connections/save", {"tela_mode": "external"})
            engine.switch_off.assert_called_once_with()

    async def test_connections_validate_before_persisting(self):
        raw = {
            "base_url": "http://localhost:1234/v1/chat/completions/",
            "model": "demo",
            "api_key": "unused",
            "planning_limit": 12,
        }
        await self.post("connections/save", raw)
        saved = film.load(config.FILE)
        self.assertEqual(saved["base_url"], "http://localhost:1234/v1")
        self.assertNotIn("api_key", saved)
        for bad in [
            {"tela": "http://localhost:99999"},
            {"mode": "bad"},
            {"model": "x" * 201},
            {"tela_models": "x" * 1025},
            {"tela_mode": "bad"},
            {"planning_limit": 3},
            {"base_url": "https://user@localhost/v1"},
            {"image_url": "file:///tmp"},
        ]:
            await self.post("connections/save", dict(raw, **bad), 400)
        self.assertEqual(film.load(config.FILE), saved)
        info = await (await self.client.get("/api/projects")).json()
        self.assertEqual(info["planning_limit"], 12)
        self.assertEqual(info["model"], "demo")

    async def test_probe_scopes_authorization_and_reports_partial_failure(self):
        calls = []
        responses = {
            "/v1/models": {"data": [{"id": "plan"}]},
            "/health": {"ready": True},
            "/image/models": {"data": [{"id": "draw"}]},
        }

        status = 200

        async def probe(req):
            calls.append((req.path, req.headers.get("Authorization")))
            return web.json_response(
                responses[req.path], status=status if req.path == "/health" else 200
            )

        app = web.Application()
        app.router.add_get("/{name:.*}", probe)
        async with TestServer(app) as upstream:
            base = str(upstream.make_url("/v1"))
            raw = {
                "base_url": base,
                "model": "plan",
                "tela": str(upstream.make_url("/")),
                "image_url": str(upstream.make_url("/image")),
                "image_model": "draw",
            }
            with (
                patch.object(config, "IMAGE_LAB", True),
                patch.dict(os.environ, FRAMEFLOW_KEY_ORIGIN=base, FRAMEFLOW_API_KEY="sample"),
            ):
                result = await self.post("connections/test", raw)
                self.assertTrue(result["ok"])
                self.assertEqual(
                    calls,
                    [("/v1/models", "Bearer sample"), ("/health", None), ("/image/models", None)],
                )
                for path, invalid in [
                    ("/health", {"ready": False}),
                    ("/health", []),
                    ("/health", {"ready": "false"}),
                    ("/health", {"ready": 1}),
                    ("/health", {"ready": True, "ok": False}),
                    ("/v1/models", {}),
                    ("/image/models", {"data": []}),
                ]:
                    with patch.dict(responses, {path: invalid}):
                        result = await self.post("connections/test", raw)
                        self.assertFalse(result["ok"], path)
                status = 302
                self.assertFalse((await self.post("connections/test", raw))["ok"])
        self.assertFalse(config.FILE.exists())

    async def test_plan_direct_append_and_fill_over_loopback(self):
        calls = []
        plan = {"shots": [{"last": 1, "camera": "Pan right", "seconds": 3, "refs": []}]}
        beats = {
            "opening": "Mist covers the lake.",
            "middle": "A boat passes.",
            "ending": "The boat disappears.",
            "sound": "Waves lap.",
        }

        async def chat(req):
            body = await req.json()
            schema = body["response_format"]["json_schema"]["name"]
            images = [
                part for part in body["messages"][0]["content"] if part["type"] == "image_url"
            ]
            calls.append((schema, len(images)))
            result = plan if schema == "plan_shots" else beats
            return web.json_response({"choices": [{"message": {"content": json.dumps(result)}}]})

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        async with TestServer(app) as upstream:
            await self.post(
                "connections/save",
                {"base_url": str(upstream.make_url("/v1")), "model": "offline", "mode": "schema"},
            )
            state = await self.upload(await self.project())
            state = await self.run_job("plan", state)
            self.assertFalse(timeline.ready(state["shots"][0]))
            state = await self.run_job("direct", state)
            original = state["shots"][0]
            self.assertEqual(original["middle"], beats["middle"])
            state = await self.upload(state, "02_Boat.png")
            state = await self.run_job("append", state)
            self.assertEqual(len(state["shots"]), 2)
            state["shots"][1]["sound"] = "Thunder"
            state = await self.post(self.path + "/save", state)
            state = await self.run_job("write", state)
            self.assertEqual(state["shots"][0], original)
            self.assertTrue(timeline.ready(state["shots"][1]))
            self.assertEqual(state["shots"][1]["sound"], "Thunder")
        self.assertEqual(
            calls, [("plan_shots", 1), ("write_shot", 1), ("plan_shots", 2), ("write_shot", 1)]
        )

    async def test_probe_transport_failures_never_report_success(self):
        settings = {"tela_mode": "bundled", "tela_models": "fixture"}
        with (
            patch.object(managed_tela, "supported", return_value=True),
            patch.object(managed_tela.engine, "ensure", return_value="http://localhost:1"),
            patch.object(requests, "get", side_effect=requests.Timeout("private details")) as get,
        ):
            result = await self.post("connections/test", settings)
        self.assertEqual(get.call_count, 2)
        self.assertFalse(result["ok"])
        self.assertIn("Vision", result["message"])
        self.assertIn("Tela", result["message"])
        self.assertNotIn("private details", result["message"])

    async def test_render_shot_then_export_reuses_selected_take(self):
        state = await self.upload(await self.project())
        shot = self.shot(state["assets"][0]["id"])
        state["shots"] = [shot]
        state = await self.post(self.path + "/save", state)
        token = "d" * 28
        take = preview.take_path(server.paths(self.pid)[1], token)

        def generate(*args, **kwargs):
            take.parent.mkdir(parents=True)
            take.write_bytes(b"clip")
            film.save(take.with_name("result.json"), {"sha256": film.digest(take.read_bytes())})
            return take

        def assemble(out, shots, clips):
            self.assertEqual(clips, [take])
            self.assertEqual(shots[0].frames, shot["frames"])
            result = out / "Film-704p.mp4"
            result.write_bytes(b"master")
            return result

        with (
            patch("tela.take", side_effect=generate) as generate_call,
            patch.object(film, "assemble", side_effect=assemble) as assemble_call,
        ):
            state = await self.run_job("render-shot", state)
            self.assertFalse(state["film"])
            assemble_call.assert_not_called()
            self.assertEqual((await self.read())["takes"][shot["id"]]["current"], token)
            self.assertEqual((await self.client.get(self.media + "film")).status, 404)
            state = await self.run_job("render", state)
            self.assertTrue(state["film"])
            generate_call.assert_called_once()
            assemble_call.assert_called_once()
        self.assertEqual(await (await self.client.get(self.media + "film")).read(), b"master")
        state["shots"][0]["middle"] = "Tilt up"
        changed = await self.post(self.path + "/save", state)
        self.assertFalse(changed["film"])
        self.assertEqual(changed["takes"], {})
        self.assertEqual((await self.client.get(self.media + "film")).status, 404)

    async def test_bundled_health_requires_boolean_readiness_and_correct_version(self):
        valid = {"ok": True, "version": "0.4.27", "ready": True}

        async def health(req):
            return web.json_response(body, status=status)

        app = web.Application()
        app.router.add_get("/health", health)
        async with TestServer(app) as upstream:
            for status, body, expected in (
                (200, valid, True),
                (302, valid, False),
                (200, dict(valid, ready="false"), False),
                (200, dict(valid, ready=1), False),
                (200, dict(valid, ok="false"), False),
                (200, dict(valid, version="other"), False),
                (200, dict(valid, version="0.6.4"), False),
                (200, [], False),
            ):
                with self.subTest(status=status, body=body):
                    url = str(upstream.make_url("/")).rstrip("/")
                    info = await asyncio.to_thread(managed_tela.health, url)
                    self.assertEqual(bool(info.get("ready")), expected)
                    upstream_info = await asyncio.to_thread(managed_tela.health, url, managed_tela.UPSTREAM)
                    self.assertEqual(bool(upstream_info.get("ready")), body == dict(valid, version="0.6.4"))
