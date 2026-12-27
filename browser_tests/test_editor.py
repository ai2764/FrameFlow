"""Headless Chromium against the actual loopback editor and a temporary project."""

import asyncio
import io
import os
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestServer
from PIL import Image
from playwright.async_api import async_playwright, expect

import config
import film
import preview
import server
import tela
import weights


def picture(name, color):
    data = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(data, "PNG")
    return {"name": name + ".png", "mimeType": "image/png", "buffer": data.getvalue()}


def silence(name):
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(3200))
    return {"name": name + ".wav", "mimeType": "audio/wav", "buffer": data.getvalue()}


def cache_take(out, state, index, key, color):
    # VP9/Opus in MP4 also plays on Chromium builds without proprietary codecs.
    path = preview.take_path(out, key * 28)
    path.parent.mkdir(parents=True)
    frames = state["shots"][index]["frames"]
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={color}:s=1280x704:r=24",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            str(frames / 24),
            "-c:v",
            "libvpx-vp9",
            "-deadline",
            "realtime",
            "-cpu-used",
            "8",
            "-c:a",
            "libopus",
            "-movflags",
            "+faststart",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    film.save(path.with_name("result.json"), {"sha256": film.digest(path.read_bytes())})
    preview.promote(out, state, index, key * 28)


class EditorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.multiple(
                config,
                DATA=self.root,
                FILE=self.root / "settings.json",
                IMAGE_LAB=False,
            )
        )
        self.enterContext(patch.dict(os.environ, FRAMEFLOW_BUNDLE="", FRAMEFLOW_KEY_ORIGIN=""))
        app = await self.enterAsyncContext(TestServer(server.create_app()))
        playwright = await self.enterAsyncContext(async_playwright())
        browser = await playwright.chromium.launch()
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page(
            base_url=str(app.make_url("/")), viewport={"width": 1500, "height": 950}
        )
        self.page.set_default_timeout(8000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.loc = self.page.locator
        await self.page.goto(str(app.make_url("/")))
        await expect(self.loc("#status")).to_have_text("Saved")
        self.pid = await self.loc("#projects").input_value()

    async def asyncTearDown(self):
        self.assertEqual(self.errors, [])

    async def upload(self, *names):
        files = [
            picture(name, color) for name, color in zip(names, ("red", "blue", "green", "gold"))
        ]
        await self.loc("#files").set_input_files(files)
        await expect(self.loc("#keys .tile")).to_have_count(len(names))

    async def new_shot(self, tile):
        await self.loc("#keys .tile").nth(tile).click()
        await self.page.get_by_text("＋ New shot", exact=True).click()
        await expect(self.loc("#status")).to_have_text("Saved")

    async def change(self, field, value):
        await field.fill(value)
        await field.blur()
        await expect(self.loc("#status")).to_have_text("Saved")

    async def write_prompt(self):
        for beat, text in zip(
            ("opening", "middle", "ending", "sound"),
            ("Hold still", "Pan right", "Stop", "Wind"),
        ):
            await self.loc(f'[data-beat="{beat}"]').click()
            await self.change(self.loc("#prompt-" + beat), text)

    async def shots(self):
        await expect(self.loc("#status")).to_have_text("Saved")
        data = await self.page.request.get("/api/project/" + self.pid)
        return (await data.json())["state"]["shots"]

    async def test_edit_middle_keyframe_retime_reset_and_undo(self):
        await self.upload("10_End", "02_Middle", "01_Start", "11_Extra")
        tiles = self.loc("#keys .tile")
        await expect(tiles.first).to_have_attribute("title", "01_Start.png")
        await self.new_shot(1)
        clip = self.loc(".clip")
        width = (await clip.bounding_box())["width"]
        await tiles.first.drag_to(clip, target_position={"x": 35, "y": 25})
        await tiles.nth(2).drag_to(clip, target_position={"x": width - 35, "y": 25})
        chips = self.loc(".anchors .chip")
        await expect(chips).to_have_text(["Start ×", "Mid ×", "End ×"])
        await tiles.last.drag_to(clip)
        await expect(self.loc("#status")).to_contain_text("Limit per shot")
        await tiles.nth(1).click()
        await self.change(self.page.get_by_label("Rough idea + dialogue"), "Cross the bridge")
        await self.loc(".ruler").click()
        await expect(self.loc("#monitorTitle")).to_have_text("Shot 01")
        await expect(chips.nth(1)).to_have_attribute("title", "Cross the bridge · Remove")
        await expect(self.loc("#still")).to_have_attribute(
            "src", "/api/media/" + self.pid + "/" + await tiles.nth(1).get_attribute("data-k")
        )
        await self.write_prompt()
        await self.change(self.page.get_by_label("Seconds"), "2.3")
        self.assertEqual((await self.shots())[0]["frames"], 56)
        await self.loc("#previewPrompt").click()
        prompt = self.loc("dialog[open]")
        await expect(prompt).to_contain_text("<Picture 2> Pan right")
        await expect(prompt).to_contain_text("2.33s Stop")
        await expect(prompt).to_contain_text("Cross the bridge")
        await self.page.keyboard.press("Escape")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        await chips.nth(1).click()
        await expect(chips).to_have_count(3)
        self.page.once("dialog", lambda dialog: dialog.accept())
        await chips.nth(1).click()
        await expect(chips).to_have_count(2)
        await expect(self.loc("#previewPrompt")).to_be_hidden()
        await expect(self.loc("#render")).to_be_disabled()
        await self.loc("#undo").click()
        await expect(self.loc("#prompt-middle")).to_have_value("Pan right")
        await self.loc("#redo").click()
        cut = (await self.shots())[0]
        self.assertEqual(
            cut["keys"], [await tiles.nth(i).get_attribute("data-k") for i in (0, 2)]
        )
        self.assertTrue(all(not cut[k] for k in ("opening", "middle", "ending", "sound")))

    async def test_reorder_merge_and_split_keep_only_adjacent_motion_links(self):
        await self.upload("1_A", "2_B", "3_C", "4_D")
        for i in range(4):
            await self.new_shot(i)
        for i in range(3):
            await self.loc(".seam button").nth(i).click()
            await self.loc("#motion").click()
        original = await self.shots()
        a, b, c, d = [shot["id"] for shot in original]
        self.assertEqual([shot.get("motion_from") for shot in original], [None, a, b, c])
        clips = self.loc(".clip")
        await clips.first.drag_to(clips.nth(1))
        await expect(self.loc(".seam button")).to_have_text(["Cut", "Cut", "Motion →"])
        moved = await self.shots()
        self.assertEqual([shot["id"] for shot in moved], [b, a, c, d])
        self.assertEqual([shot.get("motion_from") for shot in moved], [None, None, None, c])
        await self.loc("#undo").click()
        self.assertEqual(await self.shots(), original)
        await clips.nth(1).click()
        await self.page.get_by_text("Shot tools", exact=True).click()
        await self.page.get_by_text("Merge next", exact=True).click()
        merged = await self.shots()
        self.assertEqual(merged[1]["keys"], original[1]["keys"] + original[2]["keys"])
        self.assertEqual([shot.get("motion_from") for shot in merged], [None, a, None])
        await self.page.get_by_text("Shot tools", exact=True).click()
        await self.page.get_by_text("Split last", exact=True).click()
        split = await self.shots()
        self.assertEqual([shot["keys"] for shot in split], [shot["keys"] for shot in original])
        self.assertEqual([shot.get("motion_from") for shot in split], [None, a, None, None])

    async def test_shared_dialogue_and_late_voice_motion_conflict(self):
        await self.upload("1_Begin", "2_Alex asks “Ready?”", "3_Jo says “Yes!”")
        await self.loc("#voiceFiles").set_input_files(silence("Alex"))
        await expect(self.loc(".voiceRow")).to_have_count(1)
        await self.new_shot(0)
        await self.loc("#keys .tile").nth(1).click()
        await self.page.get_by_text("Add to shot 01").click()
        await self.write_prompt()
        await self.new_shot(2)
        seam = self.loc(".seam button")
        await seam.click()
        await self.loc("#reuse").click()
        await expect(self.loc(".anchors .chip").first).to_have_text("Shared ×")
        await expect(self.loc(".voiceCell")).to_have_text(["Alex", "Jo · No WAV"])
        await self.write_prompt()
        left, right = await self.shots()
        self.assertEqual(left["keys"][-1], right["keys"][0])
        self.assertEqual(left["middle"], "Pan right")
        await self.loc("#previewPrompt").click()
        prompt = self.loc("dialog[open]")
        await expect(prompt).to_contain_text("Start exactly on <Picture 1>")
        await expect(prompt).to_contain_text("Yes!")
        await expect(prompt).not_to_contain_text("Ready?")
        await expect(prompt).not_to_contain_text("<Audio 1>")
        await self.page.keyboard.press("Escape")
        await seam.click()
        await self.loc("#motion").click()
        await expect(seam).to_have_text("Motion →")
        self.assertEqual((await self.shots())[1]["motion_from"], left["id"])
        await expect(self.loc("#renderShot")).to_be_disabled()
        await expect(self.loc("#render")).to_be_enabled()
        await asyncio.to_thread(
            cache_take, server.paths(self.pid)[1], server.read(self.pid), 0, "a", "blue"
        )
        await self.page.reload()
        await expect(self.loc(".clip.hasVideo")).to_have_count(1)
        await self.loc("#next").click()
        await expect(self.loc("#renderShot")).to_be_enabled()
        await self.loc("#voiceFiles").set_input_files(silence("Jo"))
        await expect(seam).to_have_text("Check link")
        await expect(self.loc("#render")).to_be_disabled()
        await expect(self.loc("#renderShot")).to_be_disabled()
        await expect(self.loc("#renderShot")).to_have_attribute(
            "title", "Turn off Motion Context for shot 02"
        )
        await seam.click()
        await expect(self.loc("#motionHelp")).to_contain_text("cannot use both")
        await self.loc("#motion").click()
        self.assertNotIn("motion_from", (await self.shots())[1])
        await expect(self.loc("#render")).to_be_enabled()
        await expect(self.loc("#renderShot")).to_be_enabled()
        await seam.click()
        await expect(self.loc("#motion")).to_be_disabled()
        await self.page.keyboard.press("Escape")
        await self.loc("#previewPrompt").click()
        await expect(prompt).to_contain_text("<Audio 1> defines only Jo")

    async def test_take_selection_motion_cache_playback_and_export(self):
        await self.upload("1_First", "2_Second")
        for i in range(2):
            await self.new_shot(i)
            await self.change(self.page.get_by_label("Seconds"), "1")
            await self.write_prompt()
        await self.loc(".seam button").click()
        await self.loc("#motion").click()
        await self.shots()
        state = server.read(self.pid)
        out = server.paths(self.pid)[1]
        for index, key, color in [(0, "a", "blue"), (0, "b", "green"), (1, "c", "gold")]:
            await asyncio.to_thread(cache_take, out, state, index, key, color)
        await self.page.reload()
        await expect(self.loc(".clip.hasVideo")).to_have_count(2)
        await self.loc(".seam button").click()
        await self.loc("#motion").click()
        await expect(self.loc(".clip.hasVideo")).to_have_count(1)
        await self.loc("#undo").click()
        await expect(self.loc(".clip.hasVideo")).to_have_count(2)
        video = self.loc("#video")
        await expect(video).to_be_visible()
        await self.loc(".ruler").click(position={"x": 200, "y": 8})
        clock = await self.loc("#clock").text_content()
        self.assertNotEqual(clock, "00:00:00")
        await self.loc("#takeList").select_option(label="Take 01")
        await expect(self.loc("#status")).to_contain_text("Motion changed")
        await expect(self.loc("#clock")).to_have_text(clock)
        await self.loc("#next").click()
        await expect(self.loc("#monitorTitle")).to_have_text("Shot 02 · Pending")
        await expect(self.loc("#still")).to_be_visible()
        await expect(video).to_be_hidden()
        await self.loc("#back").click()
        await self.loc("#takeList").select_option(label="Take 02")
        await expect(self.loc(".clip.hasVideo")).to_have_count(2)
        await self.loc("#play").click()
        await expect(self.loc("#monitorTitle")).to_have_text("Shot 02")
        await expect(self.loc("#play")).to_have_text("▶")
        await expect(self.loc("#clock")).to_have_text("00:01:19")
        await self.loc("#source").click()
        await expect(self.loc("#still")).to_be_visible()
        await expect(video).to_be_hidden()
        with patch("tela.take", side_effect=AssertionError("Cached clips must be reused")):
            await self.loc("#render").click()
            await expect(self.loc("#status")).to_have_text("Film ready", timeout=30000)
        async with self.page.expect_download() as event:
            await self.loc("#download").click()
        download = await event.value
        self.assertEqual(download.suggested_filename, "Film-704p.mp4")
        await asyncio.to_thread(tela.validate, await download.path(), 44)

    async def test_weight_manager_error_recovery_and_resume_without_network(self):
        # Tiny complete partials exercise verification and publication, never HTTP.
        catalog = {}
        for name, (repo, rev, path, _, _) in weights.CATALOG.items():
            data = name.encode()
            catalog[name] = (repo, rev, path, len(data), film.digest(data))
            dest = weights.partial(self.root / "weights" / name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        self.enterContext(patch.dict(os.environ, FRAMEFLOW_BUNDLE=str(self.root)))
        self.enterContext(patch.object(weights, "CATALOG", catalog))
        self.enterContext(patch.object(weights, "downloads", weights.Downloads()))
        network = self.enterContext(patch("weights.requests.get", side_effect=AssertionError))
        await self.page.reload()
        await expect(self.loc("#status")).to_have_text("Saved")
        await self.loc("#provider").click()
        await self.loc("#model").fill("test-planner")
        await self.loc("#telaModels").fill("relative")
        await self.loc("#manageWeights").click()
        license_link = self.loc("#weightsPanel a", has_text="H3 license")
        await expect(license_link).to_have_attribute("rel", "noopener noreferrer")
        await expect(self.loc("#weightStatus")).to_contain_text("absolute path")
        await expect(self.loc("#fetchWeights")).to_be_disabled()
        folder = str(self.root / "weights")
        await self.loc("#weightRoot").fill(folder)
        await self.loc("#weightScan").click()
        await expect(self.loc("#weightFiles em")).to_have_text(["Partial"] * 6)
        await self.loc("#fetchWeights").click()
        await expect(self.loc("#countWeights")).to_have_text("6 of 6 found")
        await self.loc("#useWeights").click()
        await expect(self.loc("#telaModels")).to_have_value(folder)
        await expect(self.loc("#model")).to_have_value("test-planner")
        network.assert_not_called()
