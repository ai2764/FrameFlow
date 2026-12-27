import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import film
import preview
import tela


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.state = dict(
            film=True,
            assets=[dict(id=k, label=k, sha=k, kind="keys") for k in "abc"],
            shots=[dict(id=k, keys=[k], refs=[], frames=90, motion_from=prev)
                   for k, prev in zip("abc", (None, "a", "b"))],
        )
        for k in "abcd":
            path = self.path(k)
            path.parent.mkdir(parents=True)
            path.write_bytes(k.encode())
            film.save(path.with_name("result.json"), {"sha256": film.digest(path.read_bytes())})
        film.save(self.out / "timeline.json", [
            dict(file=f"takes\\{k*28}\\take.mp4", frames=90) for k in "abc"
        ])

    def path(self, k):
        return preview.take_path(self.out, k * 28)

    def active(self):
        return preview.active(self.out, self.state)

    def test_previous_cut_and_motion_chain(self):
        self.assertEqual(list(self.active()), list("abc"))
        self.state["film"] = False
        preview.promote(self.out, self.state, 0, "d" * 28)
        self.assertEqual(list(self.active()), ["a"])
        self.assertEqual(len(self.active()["a"]["options"]), 2)
        preview.promote(self.out, self.state, 0, "a" * 28)
        self.assertEqual(list(self.active()), list("abc"))
        self.assertEqual(self.active()["a"]["options"][0]["key"], "d" * 28)

    def test_select_older_take_keeps_numbers_and_filters_stale_inputs(self):
        self.active()
        for key in "def":
            path = self.path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            preview.promote(self.out, self.state, 0, key * 28)
        options = self.active()["a"]["options"]
        self.assertEqual([t["number"] for t in options], [4, 3, 2, 1])
        preview.promote(self.out, self.state, 0, "d" * 28)
        self.assertEqual(self.active()["a"]["options"], options)
        self.assertEqual(self.active()["a"]["current"], "d" * 28)
        self.state["shots"][0]["camera"] = "Tilt"
        preview.promote(self.out, self.state, 0, "b" * 28)
        self.assertEqual(self.active()["a"]["options"], [dict(key="b"*28, number=5)])

    def test_no_migration_if_film_stale(self):
        self.state["film"] = False
        self.assertFalse(self.active())

    def test_edit_and_missing_media(self):
        self.active()
        self.state["assets"][1]["sha"] = "changed"
        self.assertEqual(list(self.active()), ["a"])
        self.state["assets"][1]["sha"] = "b"
        self.state["shots"][2]["frames"] += 17
        self.assertEqual(list(self.active()), ["a", "b"])
        self.path("a").unlink()
        self.assertFalse(self.active())

    def test_render_reuses_selection_unless_new_take(self):
        with patch("timeline.compile_shot", return_value=(None, {}, [])), patch.object(
            tela, "take", return_value=self.path("d")
        ) as generate:
            def render(fresh):
                return preview.render_one(None, self.out, self.state, 0, "", print, None, fresh)

            self.assertEqual(render(False), self.path("a"))
            generate.assert_not_called()
            self.assertEqual(render(True), self.path("d"))
            self.assertIsInstance(generate.call_args.kwargs["seed"], int)
            self.assertEqual(render(False), self.path("d"))
            generate.assert_called_once()
