"""Offline service and continuity checks. No external model calls."""

import io
import tempfile
import wave
from pathlib import Path
from unittest import TestCase, mock

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

import config
import film
import keyframes
import server
import tela
import timeline


def picture():
    buf = io.BytesIO()
    Image.new("RGB", (80, 48), "linen").save(buf, "PNG")
    return buf.getvalue()


def recording():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(3200))
    return buf.getvalue()


class VoiceReference(TestCase):
    def test_speaker_audio_is_last_and_only_on_matched_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            wav = recording()
            key = timeline.asset(d, picture(), "Closeup.png", "keys")
            ref = timeline.asset(d, picture(), "Alex.png", "refs")
            voice = timeline.voice_asset(d, wav, "Alex.wav", [])
            with self.assertRaisesRegex(ValueError, "unique"):
                timeline.voice_asset(d, wav, "alex.wav", [voice])
            with self.assertRaises(ValueError):
                timeline.voice_asset(d, picture(), "Alex.wav", [])
            with self.assertRaises(ValueError):
                timeline.voice_asset(d, wav[:44], "Sam.wav", [])
            shot = dict(
                keys=[key["id"]],
                refs=[ref["id"]],
                frames=90,
                camera="Hold shot",
                **dict.fromkeys(timeline.BEATS, "Hold the closeup."),
            )
            state = dict(assets=[voice, key, ref], shots=[shot], brief="")
            self.assertEqual(
                [c["kind"] for c in keyframes.candidates(state, 0)], ["keys", "refs"]
            )
            for text in ("Alex smiles.", "Sam asks “Ready?”"):
                key["label"] = text
                _, parts, files = timeline.compile_shot(d, state, shot, 1)
                self.assertNotIn("<Audio", str(parts))
                self.assertEqual(len(files), 2)
            key["label"] = "ALEX asks “Ready?”"
            take, parts, files = timeline.compile_shot(d, state, shot, 1)
            self.assertEqual(
                [p.name for p, _ in files], [r["file"] for r in [key, ref, voice]]
            )
            self.assertEqual(str(parts).count("<Audio 1>"), 1)
            self.assertIn("ALEX", parts["subject_definitions"])
            self.assertIn("facial features and hairstyle", parts["subject_definitions"])
            self.assertIn("hairline, hairstyle and tie position", parts["retention_analysis"])
            self.assertNotIn("facial features only", str(parts))
            without_sheet = dict(shot, refs=[])
            _, audio_only, _ = timeline.compile_shot(d, state, without_sheet, 1)
            self.assertNotIn("character sheet", audio_only["retention_analysis"])
            self.assertEqual(len(film.media(take, timeline.people([ref]))[0]), 2)
            # Stop before network I/O. Inspect requests' real multipart encoding.
            with mock.patch.object(
                tela.requests.Session, "send", side_effect=RuntimeError("captured")
            ) as send:
                with self.assertRaisesRegex(RuntimeError, "captured"):
                    tela.take(
                        "http://127.0.0.1:1", d, take, parts, files, lambda _: None
                    )
            req = send.call_args.args[0]
            self.assertEqual(req.body.count(b'name="ref";'), 3)
            self.assertLess(
                req.body.index(ref["file"].encode()),
                req.body.index(voice["file"].encode()),
            )
            self.assertIn(b"audio/wav", req.body)
            self.assertIn(wav, req.body)

    def test_env_compatibility(self):
        with mock.patch.dict(
            "os.environ",
            {
                "FRAMEHEARTH_HOME": "legacy",
                "FRAMEHEARTH_KEY_ORIGIN": "http://localhost:1234",
                "FRAMEHEARTH_API_KEY": "placeholder",
            },
            clear=True,
        ):
            self.assertEqual(config.env("HOME"), "legacy")
            self.assertEqual(
                config.api_key_name("http://localhost:1234"), "FRAMEHEARTH_API_KEY"
            )
            with mock.patch.dict(
                "os.environ",
                {
                    "FRAMEFLOW_HOME": "modern",
                    "FRAMEFLOW_KEY_ORIGIN": "http://localhost:7777",
                },
            ):
                self.assertEqual(config.env("HOME"), "modern")
                self.assertEqual(config.api_key_name("http://localhost:1234"), "")
                self.assertEqual(
                    config.api_key_name("http://localhost:7777"), "FRAMEFLOW_API_KEY"
                )


class Planning(TestCase):
    def test_motion_uses_real_prior_take_and_invalidates_cache(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            last = folder / "take.mp4"
            shot = SimpleNamespace(number="003", frames=192)
            for content in (b"previous take", b"new previous take"):
                last.write_bytes(content)
                with mock.patch.object(tela, "previous_frames", return_value=141), mock.patch.object(
                    tela.requests, "post", side_effect=RuntimeError("captured")
                ) as post:
                    with self.assertRaisesRegex(RuntimeError, "captured"):
                        tela.take("http://localhost", folder, shot, {}, [], print, previous=last)
                    args = post.call_args.kwargs
                    self.assertEqual(args["data"]["motion_context_frames"], 22)
                    self.assertEqual(args["data"]["frames"], 226)
                    self.assertEqual(args["files"][-1], ("ref", ("take.mp4", content, "video/mp4")))
            self.assertEqual(len(list(folder.glob("takes/*/request.json"))), 2)

    def test_motion_chain_is_bound_to_its_cut(self):
        import preview
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            paths = [preview.take_path(out, k * 28) for k in "abc"]
            for path in paths:
                path.parent.mkdir(parents=True)
                path.touch()
            self.check_chain(out, paths)

    def check_chain(self, out, paths):
        state = dict(assets=[], shots=[dict(id=k, keys=[], refs=[], frames=90, motion_from=prev)
                                      for k, prev in zip("abc", [None, "a", "b"])])
        with mock.patch.object(timeline, "compile_shot", return_value=(None, {}, [])), mock.patch.object(
            tela, "take", side_effect=paths
        ) as take, mock.patch.object(film, "assemble"):
            tela.render(None, out, state, "", lambda _: None)
            self.assertEqual([c.kwargs["previous"] for c in take.call_args_list], [None, *paths[:2]])
            state["shots"].pop(1)
            with self.assertRaisesRegex(ValueError, "Reconnect"):
                tela.render(None, out, state, "", lambda _: None)
            self.assertEqual(take.call_count, 3)

    def test_shared_opening_never_wraps_from_final_to_first(self):
        state = dict(shots=[dict(keys=["A", "B"]), dict(keys=["B", "A"])])
        self.assertFalse(timeline.shared_opening(state, ["A", "B"], 1))
        self.assertTrue(timeline.shared_opening(state, ["B", "A"], 2))
        self.assertFalse(timeline.shared_opening(state, ["B"], 2))

    def test_shared_ending_carries_only_layout(self):
        import copy

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            a, b, c = [
                timeline.asset(d, picture(), f"{name}.png", "keys")
                for name in ("A", "B", "C")
            ]
            b["label"] = "Alex waves. Alex asks “Ready?”"
            c["label"] = "Sam nods. Sam says “Go ahead.”"

            def shot(first, last):
                return dict(
                    id=timeline.uid(),
                    keys=[first["id"], last["id"]],
                    refs=[],
                    frames=90,
                    camera="Static two shot",
                    **dict.fromkeys(timeline.BEATS, "The camera holds."),
                )

            first, second = shot(a, b), shot(b, c)
            original = copy.deepcopy(first)
            state = dict(assets=[a, b, c], shots=[first, second], brief="")
            _, old, paths = timeline.compile_shot(d, state, first, 1)
            self.assertEqual(old["detailed_description"].count("Ready?"), 1)

            def direct(messages, spec, validate):
                text = messages[0]["content"][0]["text"]
                self.assertNotIn("Ready", text)
                self.assertNotIn("Alex waves", text)
                self.assertIn("Sam nods", text)
                self.assertIn("crop, subject size", text)
                self.assertEqual(
                    sum(x["type"] == "image_url" for x in messages[0]["content"]), 2
                )
                beats = dict.fromkeys(timeline.BEATS, "The camera holds.")
                validate(beats)
                return beats

            client = mock.Mock(model="vision")
            client.call.side_effect = direct
            timeline.redirect(d, state, 1, client, lambda _: None)
            second_shot, new, pics = timeline.compile_shot(d, state, second, 2)
            self.assertEqual(paths[-1], pics[0])
            self.assertIn("Start exactly on <Picture 1>", new["detailed_description"])
            self.assertIn("exact first frame", new["subject_definitions"])
            self.assertNotIn("exact first frame", old["subject_definitions"])
            self.assertEqual(pics[1][0].name, c["file"])
            self.assertEqual(new["detailed_description"].count("Go ahead."), 1)
            self.assertNotIn("Ready", str(new))
            self.assertNotIn("Alex waves", str(new))
            self.assertEqual(first, original)
            self.assertNotIn("motion_context_frames", tela.payload(second_shot, new))
            c["label"] = "Sam nods."
            _, silent, _ = timeline.compile_shot(d, state, second, 2)
            self.assertNotIn("<d>", silent["detailed_description"])
            self.assertIn("No speech", silent["overall_soundscape"])
            c["label"] = "Sam says “Go ahead.”"
            first["keys"] = [a["id"]]
            with self.assertRaisesRegex(ValueError, "one dialogue"):
                timeline.compile_shot(d, state, second, 2)

    def test_repeated_dialogue_with_different_punctuation(self):
        self.assertTrue(
            film.repeats_line("Where’s the track?", "He yells WHERE'S THE TRACK!")
        )
        self.assertFalse(film.repeats_line("Go!", "They are going down."))

    def test_candidate_order_and_insert(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b, person = [
                timeline.asset(root, picture(), name + ".png", kind)
                for name, kind in [("First", "keys"), ("Last", "keys"), ("Alex", "refs")]
            ]
            shots = [dict(keys=[r["id"]]) for r in (a, b)]
            state = dict(assets=[a, b, person], shots=shots, film=True, brief="At dusk")
            result = dict(
                sources=[3, 1],
                prompt="Keep the original coat",
                reason="Identity and scene",
            )

            def select(messages, spec, validate):
                self.assertEqual(
                    3, sum(x["type"] == "image_url" for x in messages[0]["content"])
                )
                with self.assertRaises(ValueError):
                    validate(dict(result, sources=[1, 1]))
                with self.assertRaises(ValueError):
                    validate(dict(result, sources=[4]))
                validate(result)
                return result

            provider = mock.Mock(model="vision")
            provider.call.side_effect = select
            plan = keyframes.choose(root, state, 1, "Alex at dusk", provider)
            self.assertEqual(plan["sources"], [person["id"], a["id"]])
            new = timeline.asset(root, picture(), "Alex at dusk.png", "keys")
            new["generation"] = plan
            keyframes.insert(state, new)
            self.assertFalse(state["film"])
            self.assertEqual([a, new, b, person], state["assets"])
            self.assertEqual([person["id"]], state["shots"][1]["refs"])
            shot, parts, files = timeline.compile_shot(
                root, state, state["shots"][1], 2
            )
            self.assertEqual([x[0].name for x in files], [new["file"], person["file"]])
            self.assertIn(
                "<Picture 2> defines the identity of Alex", parts["subject_definitions"]
            )
            req = tela.payload(shot, parts)
            self.assertNotIn("motion_context_frames", req)
            self.assertEqual(req["steps"], 6)
            self.assertEqual(req["size"], "1280x704")
            self.assertIn("detailed_description:", req["prompt"])

    def test_overlapping_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = [
                timeline.frame(
                    root, timeline.asset(root, picture(), f"Still {i}.png", "keys"), i
                )
                for i in range(14)
            ]
            provider = mock.Mock()

            def split(messages, spec, validate):
                count = sum(
                    item["type"] == "image_url" for item in messages[0]["content"]
                )
                self.assertLessEqual(count, 9)
                count = sum(
                    x.get("text", "").startswith("Position ")
                    for x in messages[0]["content"]
                )
                return {
                    "shots": [
                        {
                            "last": min(i + 2, count),
                            "camera": "Level camera",
                            "seconds": 3,
                            "refs": [],
                        }
                        for i in range(0, count, 2)
                    ]
                }

            provider.call.side_effect = split
            groups = film.split_story(frames, root, provider, "walk")
            self.assertEqual(
                [f.paths[0] for f in frames], [p for g in groups for p in g.paths]
            )
            self.assertGreater(provider.call.call_count, 1)

    def test_planning_limit_large_small_and_fallback(self):
        from provider import ModelRequestRejected

        self.assertEqual(config.parse({})["planning_limit"], 9)
        for invalid in (4, 25, True, 8.5):
            with self.assertRaises(ValueError):
                config.parse({"planning_limit": invalid})
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            keys = [
                timeline.asset(d, picture(), f"Shot {i}.png", "keys") for i in range(37)
            ]
            refs = [
                timeline.asset(d, picture(), f"{name}.png", "refs")
                for name in ("A", "B", "C")
            ]
            state = dict(assets=refs + keys, shots=[], brief="")
            for limit, reject_at in [(5, -1), (9, -1), (16, -1), (24, 2)]:
                counts = []

                def plan(messages, spec, validate):
                    batch = messages[0]["content"]
                    counts.append(sum(p["type"] == "image_url" for p in batch))
                    if len(counts) == reject_at:
                        raise ModelRequestRejected("Too many images")
                    n = sum(p.get("text", "").startswith("Position ") for p in batch)
                    result = dict(
                        shots=[
                            dict(
                                last=min(i + 3, n),
                                seconds=2,
                                refs=[1],
                                camera="Static shot",
                            )
                            for i in range(0, n, 3)
                        ]
                    )
                    validate(result)
                    return result

                client = mock.Mock(model="vision")
                client.call.side_effect = plan
                shots = timeline.plan(
                    d, state, client, lambda _: None, image_limit=limit
                )
                self.assertEqual(
                    [k for c in shots for k in c["keys"]], [a["id"] for a in keys]
                )
                self.assertEqual(max(counts), limit)
                if reject_at > 0:
                    self.assertEqual(max(counts[reject_at:]), 9)
                self.assertTrue(all(len(c["keys"] + c["refs"]) <= 9 for c in shots))

    def test_batch_rejection_does_not_hide_auth_errors(self):
        from provider import ModelRequestRejected, Provider

        service = Provider("http://localhost:1/v1", "vision", key_env="")
        with mock.patch("provider.requests.post") as post:
            for code in (400, 413, 422, 500, 401, 403, 429):
                post.return_value.status_code = code
                with self.assertRaises(RuntimeError) as exc:
                    service.call(
                        [], film.schema("plan_shots", "Plan", {}), lambda _: None
                    )
                self.assertEqual(
                    isinstance(exc.exception, ModelRequestRejected),
                    code in (400, 413, 422, 500),
                )

    def test_no_accidental_key_forwarding(self):
        with (
            mock.patch.dict(
                "os.environ", FRAMEHEARTH_KEY_ORIGIN="http://localhost:9999/v1"
            ),
            mock.patch.object(config, "FILE", Path("not-configured.json")),
        ):
            self.assertFalse(config.settings()[0].key_env)

    def test_plan_append_and_direct_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            keys = [
                timeline.asset(d, picture(), f"{i}_Scene {i}.png", "keys")
                for i in range(3)
            ]
            refs = [
                timeline.asset(d, picture(), f"{name}.png", "refs")
                for name in ("Alex", "Sam")
            ]
            state = dict(assets=keys[:2] + refs, shots=[], brief="")
            client = mock.Mock(model="vision")
            last = keys[2]
            last["label"] = "Sam says “Here!”"
            calls = []

            def call(msg, spec, validate):
                parts = msg[0]["content"]
                text = " ".join(piece.get("text", "") for piece in parts)
                count = sum(piece["type"] == "image_url" for piece in parts)
                name = spec["function"]["name"]
                calls.append(name)
                if name == "plan_shots":
                    if len(calls) == 1:
                        self.assertEqual(count, 4)
                        answer = dict(
                            shots=[
                                dict(
                                    last=i, seconds=3, camera="Static closeup", refs=[1]
                                )
                                for i in [1, 2]
                            ]
                        )
                    else:
                        self.assertEqual(count, 4)
                        self.assertNotIn("Scene 0", text)
                        self.assertIn("Scene 1", text)
                        self.assertIn("Here!", text)
                        answer = dict(
                            shots=[dict(last=1, seconds=5, camera="Pan right", refs=[])]
                        )
                else:
                    self.assertIn("Previous shot", text)
                    self.assertIn("Next shot", text)
                    self.assertEqual(count, 2)
                    self.assertEqual(
                        [p["type"] for p in parts], ["text", "image_url", "image_url"]
                    )
                    self.assertIn(
                        "Images in order: Identity sheet for Alex, Current layout 1",
                        text,
                    )
                    answer = dict(
                        opening="Alex waves at camera.",
                        middle="The camera pushes in.",
                        ending="Alex takes a breath.",
                        sound="Soft ocean waves.",
                    )
                validate(answer)
                return answer

            client.call.side_effect = call
            state["shots"] = timeline.plan(d, state, client, lambda _: None)
            self.assertEqual(calls, ["plan_shots"])
            self.assertEqual(
                [k for x in state["shots"] for k in x["keys"]],
                [r["id"] for r in keys[:2]],
            )
            self.assertFalse(any(timeline.ready(c) for c in state["shots"]))
            state["shots"][1]["middle"] = "Manual middle shot"
            state["shots"][0]["frames"] = 22
            state["assets"].append(last)
            added = timeline.plan(d, state, client, lambda _: None, append=True)
            self.assertEqual(added[0]["refs"], [refs[1]["id"]])
            self.assertEqual(added[0]["keys"], [last["id"]])
            self.assertEqual(added[0]["frames"], film.duration_frames(5))
            state["shots"].extend(added)
            with self.assertRaisesRegex(ValueError, "already"):
                timeline.plan(d, state, client, lambda _: None, append=True)
            with self.assertRaisesRegex(ValueError, "Write the prompt"):
                timeline.compile_shot(d, state, added[0], 3)
            timeline.redirect(d, state, 1, client, lambda _: None, fill_only=True)
            self.assertEqual(calls, ["plan_shots", "plan_shots", "write_shot"])
            self.assertEqual(state["shots"][0]["frames"], 22)
            self.assertEqual(state["shots"][1]["middle"], "Manual middle shot")
            self.assertFalse(timeline.ready(added[0]))
            _, prompt, files = timeline.compile_shot(d, state, state["shots"][1], 2)
            self.assertNotIn("Here!", str(prompt))
            self.assertEqual(
                [file.name for file, sha in files], [keys[1]["file"], refs[0]["file"]]
            )

    def test_fill_saves_completed_shots_before_error_and_resumes(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(config, "DATA", Path(tmp)),
        ):
            pid = timeline.uid()
            folder = Path(tmp) / pid
            folder.mkdir()
            state = dict(
                shots=[dict.fromkeys(timeline.BEATS, "") for _ in range(3)],
                revision=0,
                film=False,
            )
            state["shots"][1].update(dict.fromkeys(timeline.BEATS, "Hand edited"))
            server.save(pid, state)
            seen = []

            def write(folder, s, index, provider, report, fill_only):
                self.assertTrue(fill_only)
                seen.append(index)
                if len(seen) == 2:
                    raise ValueError("offline")
                s["shots"][index].update(dict.fromkeys(timeline.BEATS, "Directed"))

            with (
                mock.patch.object(timeline, "redirect", side_effect=write),
                mock.patch.object(config, "settings", return_value=(mock.Mock(), "")),
            ):
                for i in range(2):
                    server.JOBS[pid] = {"busy": True}
                    server.run(pid, server.read(pid), "write", 0)
                    if not i:
                        self.assertTrue(server.JOBS[pid]["error"])
                        self.assertEqual(
                            [timeline.ready(c) for c in server.read(pid)["shots"]],
                            [True, True, False],
                        )
                self.assertEqual(seen, [0, 2, 2])
                self.assertEqual(server.read(pid)["shots"][1]["sound"], "Hand edited")
                self.assertTrue(
                    all(timeline.ready(c) for c in server.read(pid)["shots"])
                )
                server.JOBS.pop(pid)


class Service(AioHTTPTestCase):
    async def get_application(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, path in [("DATA", "projects"), ("FILE", "settings.json")]:
            patch = mock.patch.object(config, name, Path(tmp.name) / path)
            patch.start()
            self.addCleanup(patch.stop)
        return server.create_app()

    async def test_voice_upload_and_remove(self):
        h = {"X-FrameFlow": "1"}
        pid = (
            await (await self.client.post("/api/projects", json={}, headers=h)).json()
        )["id"]
        path = "/api/project/" + pid
        wav = recording()
        q = {"name": "Alex.wav", "kind": "voices", "revision": 1}
        r = await self.client.post(path + "/upload", params=q, headers=h, data=wav)
        self.assertEqual(r.status, 200)
        state = await r.json()
        voice = state["assets"].pop()
        media = "/api/media/" + pid + "/" + voice["id"]
        r = await self.client.get(media)
        self.assertEqual(r.content_type, "audio/wav")
        self.assertEqual(await r.read(), wav)
        r = await self.client.post(path + "/save", json=state, headers=h)
        self.assertEqual(r.status, 200)
        self.assertEqual((await self.client.get(media)).status, 404)

    async def test_project_reload_and_edit_conflict(self):
        h = {"X-FrameHearth": "1"}
        self.assertEqual((await self.client.post("/api/projects", json={})).status, 403)
        res = await self.client.post("/api/projects", headers=h, json={})
        path = "/api/project/" + (await res.json())["id"]
        params = dict(name="01_Sunrise.png", revision=1, kind="keys")
        r = await self.client.post(
            path + "/upload", params=params, headers=h, data=picture()
        )
        a = (await r.json())["assets"][0]
        self.assertEqual(a["label"], "Sunrise")
        r = await self.client.post(
            path + "/upload", params=params, headers=h, data=picture()
        )
        self.assertEqual(r.status, 409)
        state = (await (await self.client.get(path)).json())["state"]
        self.assertEqual(len(state["assets"]), 1)
        self.assertEqual(state["revision"], 2)
        r = await self.client.post(
            path + "/keyframe", headers=h, json=dict(revision=2, index=1, idea="Late")
        )
        self.assertEqual(r.status, 400)

    async def test_image_preview_is_separate_and_insert_is_atomic(self):
        import asyncio

        h = {"X-FrameHearth": "1"}
        r = await self.client.post("/api/projects", headers=h, json={})
        proj = (await r.json())["id"]
        path = "/api/project/" + proj
        params = {"revision": 1, "index": 0, "idea": "Light over the ocean"}

        def fake(folder, state, plan, base, model):
            return dict(
                timeline.asset(folder, picture(), "Ocean.png", "keys"), generation=plan
            )

        plan = dict(
            position=0,
            idea=params["idea"],
            sources=[],
            prompt="Sun and waves",
            reason="Empty bin",
        )
        with (
            mock.patch.object(config, "IMAGE_LAB", True),
            mock.patch.object(keyframes, "choose", return_value=plan),
            mock.patch.object(keyframes, "generate", side_effect=fake),
        ):
            for action in ("discard", "accept"):
                start = await self.client.post(
                    path + "/keyframe", headers=h, json=params
                )
                self.assertEqual(start.status, 200)
                for _ in range(50):
                    current = await (await self.client.get(path)).json()
                    if not current["job"]["busy"]:
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(current["state"]["shots"], [])
                cid = current["job"]["candidate"]["id"]
                resp = await self.client.get("/api/media/" + proj + "/" + cid)
                self.assertEqual(await resp.read(), picture())
                push = await self.client.post(
                    path + "/" + action, headers=h, json=dict(revision=1, id=cid)
                )
                self.assertEqual(push.status, 200)
                state = await push.json()
                self.assertEqual(len(state["shots"]), int(action == "accept"))
        self.assertEqual(state["shots"][0]["keys"], [cid])
        self.assertEqual(state["revision"], 2)
        stale = await self.client.post(
            path + "/accept", headers=h, json=dict(revision=1, id=cid)
        )
        self.assertEqual(stale.status, 409)
        server.JOBS.pop(proj, None)
