"""Real FFmpeg integration with synthetic frames and an in-process Tela HTTP double."""

import asyncio
import base64
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

import film
import preview
import tela
import timeline
from test_framehearth import picture, recording


def cut(name, *keys, **extra):
    return dict(id=name, keys=[a["id"] for a in keys], refs=[], frames=22,
                camera="Dolly in", opening="The lens widens.", middle="Leaves drift down.",
                ending="The lens settles.", sound="Soft wind.", **extra)


class Edits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a, self.b, self.c, self.d = assets = [
            timeline.asset(self.root, picture(), name + ".png", "keys")
            for name in ("Door", "Window", "Street", "Garden")
        ]
        self.left = cut("left", self.a, self.b)
        self.right = cut("right", self.b, self.c, self.d)
        self.state = dict(assets=assets, shots=[self.left, self.right], brief="")

    def compile(self):
        return timeline.compile_shot(self.root, self.state, self.right, 2)

    def test_edit_middle_layout_and_resize_rebuilds_timing(self):
        before = preview.signature(self.state, 1, None)
        self.right["keys"][1] = self.a["id"]
        self.assertNotEqual(before, preview.signature(self.state, 1, None))
        self.right["frames"] = 90
        shot, parts, files = self.compile()
        self.assertTrue(shot.shared_opening)
        self.assertEqual([p.name for p, _ in files], [a["file"] for a in (self.b, self.a, self.d)])
        self.assertIn("1.25–2.50s <Picture 2>", parts["detailed_description"])
        self.assertIn("2.50–3.75s", parts["detailed_description"])
        self.right["keys"].pop(0)
        shot, parts, _ = self.compile()
        self.assertFalse(shot.shared_opening)
        self.assertIn("End on <Picture 2>", parts["detailed_description"])
        self.assertNotIn("<Picture 3>", str(parts))

    def test_only_actual_speaker_invalidates_take(self):
        self.b["label"] = 'Alex asks “Anyone there?”'
        self.c["label"] = 'Alex turns. Sam says “Here!”'
        before = [preview.signature(self.state, i, None) for i in range(2)]
        self.state["assets"].append(timeline.voice_asset(self.root, recording(), "Alex.wav", []))
        self.assertNotEqual(before[0], preview.signature(self.state, 0, None))
        self.assertEqual(before[1], preview.signature(self.state, 1, None))
        self.state["assets"].append(timeline.voice_asset(self.root, recording(), "sam.wav", []))
        self.assertNotEqual(before[1], preview.signature(self.state, 1, None))
        _, parts, files = self.compile()
        self.assertIn("Here!", parts["detailed_description"])
        self.assertNotIn("Anyone there", str(parts))
        self.assertEqual(files[-1][0].name, self.state["assets"][-1]["file"])

    def test_motion_voice_conflict_fails_before_submitting_any_shot(self):
        self.c["label"] = 'Sam says “Over here!”'
        self.state["assets"].append(timeline.voice_asset(self.root, recording(), "Sam.wav", []))
        self.right["motion_from"] = self.left["id"]
        with patch("tela.take") as submit:
            with self.assertRaisesRegex(ValueError, "Shot 2 uses a voice"):
                tela.render(self.root, self.root, self.state, "", print)
            submit.assert_not_called()
        self.right.pop("motion_from")
        self.assertIn("<Audio 1>", self.compile()[1]["subject_definitions"])

    def test_invalid_tracks_and_unfinished_prompt(self):
        for change, error in [
            (dict(middle=" "), "Write the prompt"), (dict(frames=23), "length"),
            (dict(keys=[]), "distinct"), (dict(refs=[self.a["id"]]), "image tracks"),
            (dict(keys=[self.a["id"]] * 2), "distinct"),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                timeline.compile_shot(self.root, self.state, dict(self.right, **change), 2)
        self.c["label"] = 'Sam says “Hello!”'
        self.d["label"] = 'Lee says “Bye!”'
        with self.assertRaisesRegex(ValueError, "one dialogue"):
            self.compile()

    def test_ticket_recovery_does_not_double_submit(self):
        shot, parts, files = self.compile()
        post = Mock(status_code=200)
        post.json.return_value = {"id": "ticket"}
        def run():
            tela.take("http://localhost", self.root, shot, parts, files, print)
        with patch("tela.requests.post", return_value=post) as submit, patch("tela.requests.get") as poll:
            poll.side_effect = [TimeoutError, Mock(status_code=404)]
            with self.assertRaises(TimeoutError):
                run()
            with self.assertRaisesRegex(ValueError, "no longer"):
                run()
            submit.assert_called_once()
            self.assertTrue(list(self.root.glob("takes/*/expired.json")))
            failure = Mock(status_code=200)
            failure.json.return_value = {"status": "failed", "error": "bad input"}
            poll.side_effect = [failure]
            with self.assertRaisesRegex(RuntimeError, "bad input"):
                run()
            self.assertEqual(submit.call_count, 2)
            self.assertTrue(list(self.root.glob("takes/*/failed.json")))

    def test_unconfirmed_submission_requires_manual_review(self):
        shot, parts, files = self.compile()
        with patch("tela.requests.post", side_effect=TimeoutError) as post:
            with self.assertRaises(TimeoutError):
                tela.take("", self.root, shot, parts, files, print)
            with self.assertRaisesRegex(RuntimeError, "Unconfirmed"):
                tela.take("", self.root, shot, parts, files, print)
            post.assert_called_once()

    def test_bad_tela_replies_are_actionable(self):
        for status, body, message in [
            (422, {"error": {"message": "bad seed"}}, "bad seed"),
            (500, [], "Tela HTTP 500"), (200, [], "invalid"),
            (302, {"id": "wrong"}, "Tela HTTP 302"),
        ]:
            response = Mock(status_code=status)
            response.json.return_value = body
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, message):
                tela.checked(response)


def clip(path, frames, first_color, second_color=None):
    # The continuation has a matching 22-frame prefix followed by different footage.
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"color=c={first_color}:s=1280x704:r=24", "-f", "lavfi", "-i",
           "anullsrc=r=48000:cl=stereo"]
    if second_color:
        cmd += ["-vf", f"drawbox=color={second_color}:t=fill:enable='gte(n,22)'"]
    subprocess.run(cmd + ["-t", str(frames / 24), "-c:v", "libx264", "-preset",
                          "ultrafast", "-c:a", "aac", str(path)], check=True, timeout=45)


class Export(AioHTTPTestCase):
    async def get_application(self):
        self.enterContext(patch.dict(os.environ, NO_PROXY='*'))
        self.posts = []
        self.options = []
        app = web.Application()

        async def submit(req):
            form = await req.post()
            self.options.append((form.get("audio"), form.get("options"), form.get("extend")))
            self.posts.append((form["frames"], form.get("motion_context_frames"),
                               [p.content_type for p in form.getall("ref")]))
            return web.json_response({"id": str(len(self.posts))})

        async def completed(req):
            return web.json_response({"status": "completed"})

        async def content(req):
            return web.FileResponse(self.root / (req.match_info["id"] + ".mp4"))

        app.router.add_post("/v1/videos", submit)
        app.router.add_get("/v1/videos/{id}", completed)
        app.router.add_get("/v1/videos/{id}/content", content)
        return app

    async def test_tela_064_native_motion(self):
        await self.check_export(native=True)

    async def test_shot_to_continuation_to_master_and_reuse(self):
        await self.check_export(native=False)

    async def check_export(self, native):
        with tempfile.TemporaryDirectory() as tmp:
            self.root = Path(tmp)
            out = self.root / "output"
            a, b = [timeline.asset(self.root, picture(), label + ".png", "keys") for label in "ab"]
            state = dict(assets=[a, b], shots=[cut("a", a), cut("b", b, motion_from="a")])
            first, raw = self.root / "1.mp4", self.root / "2.mp4"
            await asyncio.to_thread(clip, first, 22, "white")
            await asyncio.to_thread(clip, raw, 56, "white", "black")
            url = str(self.client.make_url("/")).rstrip("/")
            def export():
                return tela.render(self.root, out, state, url, lambda _: None, native=native)
            master = await asyncio.to_thread(export)
            summary = [(n, h, len(refs)) for n, h, refs in self.posts]
            if native:
                self.assertEqual(summary, [("22", None, 1), ("56", None, 1)])
                data = "data:video/mp4;base64," + base64.b64encode(first.read_bytes()).decode("ascii")
                self.assertEqual(self.options, [(None, "audio=generate", None),
                                                (None, "audio=generate", data + ":22:at=0:tail:no-audio")])
                requests = list(out.glob("takes/*/request.json"))
                self.assertEqual(len(requests), 2)
                self.assertTrue(all("base64" not in p.read_text(encoding="utf8") for p in requests))
            else:
                self.assertEqual(summary, [("22", None, 1), ("56", "22", 2)])
                self.assertEqual(self.posts[1][-1][-1], "video/mp4")
            await asyncio.to_thread(tela.validate, master, 44)
            entries = film.load(out / "timeline.json")
            self.assertEqual([e["start"] for e in entries], [0, 0.917])
            second = out / entries[1]["file"]
            self.assertEqual(await asyncio.to_thread(tela.previous_frames, second), 22)
            # The 56-frame raw clip begins white and ends black. Only its tail
            # should match the black take after the history has been trimmed.
            await asyncio.to_thread(tela.check_history, raw, second)
            with self.assertRaisesRegex(ValueError, "previous 22"):
                await asyncio.to_thread(tela.check_history, first, second)
            self.assertEqual(set(preview.active(out, state)), {"a", "b"})
            original = master.stat().st_mtime_ns
            self.assertEqual(await asyncio.to_thread(export), master)
            self.assertEqual(master.stat().st_mtime_ns, original)
            self.assertEqual(len(self.posts), 2)
            state["shots"][0]["middle"] = "The camera stops."
            self.assertFalse(preview.active(out, state))
            state["shots"][1].pop("motion_from")
            self.assertFalse(preview.active(out, state))
            state["shots"][0]["middle"] = "Leaves drift down."
            self.assertEqual(set(preview.active(out, state)), {"a"})
            state["shots"][1]["motion_from"] = "a"
            self.assertEqual(set(preview.active(out, state)), {"a", "b"})
            with self.assertRaisesRegex(RuntimeError, "length"):
                await asyncio.to_thread(film.assemble, out, [Mock(frames=39, number="1")], [second])
