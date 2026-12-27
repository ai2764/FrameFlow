"""Round-trip the optional image client and bridge without loading a model."""

import asyncio
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestServer

import keyframes
import qwen_bridge
import timeline
from test_framehearth import picture


class ImageBridge(AioHTTPTestCase):
    async def get_application(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, NO_PROXY="*"))
        self.enterContext(patch.object(qwen_bridge, "time", SimpleNamespace(sleep=lambda _: None)))
        self.pending = []
        self.rendering = 0
        self.uploads = []
        self.freed = []
        self.output = picture()
        self.graph = None
        self.execution_error = False
        self.history_polls = 0

        async def backend(req):
            if req.path == "/queue":
                return web.json_response(dict(queue_pending=self.pending, queue_running=[]))
            if req.path == "/health":
                return web.json_response(dict(jobs_in_progress=self.rendering, jobs_queued=0))
            if req.path == "/upload/image":
                image = (await req.post())["image"]
                self.uploads.append((image.filename, image.file.read()))
                return web.json_response({"name": image.filename})
            if req.path == "/prompt":
                self.graph = (await req.json())["prompt"]
                return web.json_response({"prompt_id": "sample"})
            if req.path == "/history/sample":
                self.history_polls += 1
                if self.history_polls == 1:
                    return web.json_response({})
                if self.execution_error:
                    message = ["execution_error", {"exception_message": "backend stopped"}]
                    entry = {"outputs": {}, "status": {"messages": [message]}}
                else:
                    entry = {"outputs": {"14": {"images": [{"filename": "result.png"}]}}}
                return web.json_response({"sample": entry})
            if req.path == "/view" and req.query["filename"] == "result.png":
                return web.Response(body=self.output, content_type="image/png")
            if req.path == "/free":
                self.freed.append(await req.json() if req.can_read_body else {})
                return web.json_response({})
            raise web.HTTPNotFound()

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", backend)
        remote = await self.enterAsyncContext(TestServer(app))
        url = str(remote.make_url("/")).rstrip("/")
        self.args = SimpleNamespace(backend=url, share_gpu=url, steps=40)
        self.model = "qwen-image-2.1"
        return qwen_bridge.application(self.args)

    async def generate(self, *sources):
        state = dict(assets=sources)
        plan = dict(idea="A doorway", prompt="An empty doorway at sunset.",
                    position=0, sources=[a["id"] for a in sources])
        return await asyncio.to_thread(
            keyframes.generate, self.root, state, plan, str(self.client.make_url("/v1")), self.model
        )

    async def test_generation_and_ordered_edits(self):
        models = await self.client.get("/v1/models")
        self.assertEqual((await models.json())["data"][0]["id"], self.model)
        first = await self.generate()
        self.assertEqual(self.uploads, [])
        self.assertEqual((self.root / first["file"]).read_bytes(), self.output)
        self.assertEqual(self.freed, [{}, {"unload_models": True, "free_memory": True}])
        self.assertEqual(self.history_polls, 2)
        self.args.share_gpu = ""
        ref = timeline.asset(self.root, picture(), "Person.png", "refs")
        result = await self.generate(ref, first)
        self.assertEqual(result["generation"]["sources"], [ref["id"], first["id"]])
        self.assertEqual(result["generation"]["image_model"], self.model)
        self.assertEqual([self.graph[str(i)]["inputs"]["image"] for i in (4, 5)],
                         [item[0] for item in self.uploads])
        self.assertEqual(self.graph["10"]["inputs"]["images.image_2"], ["5", 0])
        self.assertEqual(self.graph["12"]["inputs"]["steps"], 40)
        self.assertEqual(len(self.freed), 2)

    async def test_conflicts_and_backend_failure_propagate(self):
        self.pending = [1]
        with self.assertRaisesRegex(RuntimeError, "422.*queue is busy"):
            await self.generate()
        self.pending = []
        self.rendering = 1
        with self.assertRaisesRegex(RuntimeError, "Tela is rendering"):
            await self.generate()
        self.assertEqual(self.freed, [])
        self.rendering = 0
        self.execution_error = True
        with self.assertRaisesRegex(RuntimeError, "backend stopped"):
            await self.generate()
        self.assertTrue(self.freed[-1]["unload_models"])

    async def test_wrong_model_origin_prompt_or_changed_file(self):
        path = "/v1/images/generations"
        params = dict(model=self.model, size="1280x704", prompt="Daylight")
        result = await self.client.post(path, json=params, headers={"Origin": "https://example.invalid"})
        self.assertEqual(result.status, 403)
        for invalid in ({"model": "bad"}, {"prompt": " "}, {"size": "other"}):
            result = await self.client.post(path, json=params | invalid)
            self.assertEqual(result.status, 422)
        src = timeline.asset(self.root, picture(), "Scene.png", "keys")
        (self.root / src["file"]).write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "changed"):
            await self.generate(src)
        self.assertIsNone(self.graph)

    async def test_choose_reduces_large_batches_and_preserves_order(self):
        assets = [timeline.asset(self.root, picture(), f"Ref{i}.png", "refs") for i in range(11)]
        state = dict(assets=assets, brief="", shots=[])
        provider = Mock(model="vision")
        sizes = []

        def choose(messages, spec, validate):
            sizes.append(len(messages[0]["content"]) // 2)
            selection = dict(sources=[2, 1], prompt="A doorway", reason="Preserve framing")
            for invalid in ([True], [1, 1], [0], [1, 2, 3, 4]):
                with self.assertRaisesRegex(ValueError, "unique"):
                    validate(dict(selection, sources=invalid))
            validate(selection)
            return selection

        provider.call.side_effect = choose
        plan = keyframes.choose(self.root, state, 0, "Scene", provider)
        self.assertEqual(sizes, [9, 4])
        self.assertEqual(plan["sources"], [assets[1]["id"], assets[0]["id"]])
