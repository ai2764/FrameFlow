"""Exercise the real chat transport against a local scripted model server."""

import asyncio
import json
import os
from unittest.mock import patch

import requests
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

import film
from provider import ModelRequestRejected, Provider


class ChatAPI(AioHTTPTestCase):
    async def get_application(self):
        self.enterContext(
            patch.dict(
                os.environ,
                NO_PROXY="*",
                FRAMEFLOW_TEST_TOKEN="sample-value",
                FRAMEFLOW_TEST_MISSING="",
            )
        )
        self.calls = []
        self.responses = []
        self.tool = film.schema("direct", "Direct the shot", {"move": {"type": "string"}})
        self.dialog = [{"role": "user", "content": "Plan the camera movement."}]

        async def chat(req):
            self.calls.append((req.headers.get("Authorization"), await req.json()))
            reply = self.responses.pop(0)
            if isinstance(reply, int):
                return web.Response(status=reply)
            return web.json_response({"choices": [reply]})

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        return app

    async def call(self, mode="tools", validate=lambda _: None, key_env=""):
        url = str(self.client.make_url("/v1"))
        provider = Provider(url, "qwen4-test", mode=mode, key_env=key_env)
        return await asyncio.to_thread(provider.call, self.dialog, self.tool, validate)

    @staticmethod
    def reply(**message):
        return {"message": message}

    async def test_tool_choice_retry_and_authorization(self):
        def response(name, move):
            fn = {"name": name, "arguments": json.dumps({"move": move})}
            return self.reply(tool_calls=[{"function": fn}])

        def validate(args):
            if args["move"] not in ("pan", "tilt"):
                raise ValueError("Use pan or tilt")

        self.responses = [
            response("other", "pan"),
            response("direct", "hold"),
            response("direct", "tilt"),
        ]
        result = await self.call(validate=validate, key_env="FRAMEFLOW_TEST_TOKEN")
        self.assertEqual(result, {"move": "tilt"})
        self.assertEqual([auth for auth, _ in self.calls], ["Bearer sample-value"] * 3)
        payload = self.calls[-1][1]
        self.assertEqual(payload["tools"], [self.tool])
        self.assertEqual(payload["tool_choice"], "required")
        self.assertIn("Unexpected function", payload["messages"][1]["content"])
        self.assertIn("Use pan or tilt", payload["messages"][2]["content"])
        self.assertEqual(len(self.dialog), 1)

    async def test_schema_handles_local_reasoning_only_after_complete_object(self):
        self.dialog[0]["content"] = [{"type": "text", "text": "Move"}]
        result = '{"move":"zoom"}'
        self.responses = [
            dict(self.reply(content=result), finish_reason="length"),
            self.reply(reasoning_content="Explanation " + result),
            self.reply(reasoning_content=result),
        ]
        self.assertEqual(await self.call("schema"), {"move": "zoom"})
        self.assertEqual(len(self.dialog[0]["content"]), 1)
        auth, payload = self.calls[0]
        self.assertIsNone(auth)
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertEqual(len(payload["messages"][0]["content"]), 2)
        self.responses = [self.reply(content=result)]
        self.dialog[0]["content"] = "Move"
        await self.call("schema")
        self.assertIn("JSON object", self.calls[-1][1]["messages"][0]["content"])

    async def test_json_fence_and_rejection_after_three_invalid_replies(self):
        self.responses = [self.reply(content='```json\n{"move":"pan"}\n```')]
        self.assertEqual(await self.call("json"), {"move": "pan"})
        self.responses = [
            self.reply(content=body)
            for body in ("missing", '{"extra":1,"move":"pan"}', '{"move":"sample-value"}')
        ]
        with self.assertRaisesRegex(ValueError, "Three invalid model responses") as err:
            await self.call("json", key_env="FRAMEFLOW_TEST_TOKEN")
        self.assertNotIn("sample-value", str(err.exception))
        self.assertIn("Unexpected credential", str(err.exception))
        self.assertEqual(len(self.calls), 4)

    async def test_rejections_are_distinct_from_auth_and_quota_errors(self):
        for status in (400, 413, 422, 500, 401, 403, 404, 429, 503):
            with self.subTest(status=status):
                self.responses = [status]
                with self.assertRaisesRegex(RuntimeError, f"HTTP {status}") as err:
                    await self.call()
                self.assertEqual(
                    isinstance(err.exception, ModelRequestRejected), status in (400, 413, 422, 500)
                )
        self.assertEqual(len(self.calls), 9)

    async def test_configuration_and_transport_failures(self):
        base = str(self.client.make_url("/v1/chat/completions"))
        with self.assertRaisesRegex(ValueError, "environment variable"):
            Provider(base, "model", key_env="invalid key")
        for model, key in [("", ""), ("model", "FRAMEFLOW_TEST_MISSING")]:
            with self.assertRaises(ValueError):
                Provider(base, model, key_env=key).call(self.dialog, self.tool, None)
        with patch(
            "provider.requests.post", side_effect=requests.Timeout("sensitive details")
        ) as post:
            with self.assertRaisesRegex(RuntimeError, "Timeout") as err:
                Provider(base, "model", key_env="").call(self.dialog, self.tool, None)
            self.assertNotIn("sensitive details", str(err.exception))
            self.assertEqual(post.call_args.args[0], base)
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual(self.calls, [])
