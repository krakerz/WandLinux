import tempfile
import time
import tkinter
import tkinter.messagebox
import unittest
from pathlib import Path
from unittest import mock

try:
    from wandlinux import gui
except ImportError:
    gui = None

from wandlinux import targets


@unittest.skipUnless(gui is not None, "tkinter not importable")
class ArgvBuilderTests(unittest.TestCase):
    def test_attach_argv_steam(self):
        t = targets.Target(kind="steam", prefix=Path("/x/pfx"), appid="42", name="G")
        argv = targets.attach_argv(t, game_exe="Game.exe", shared_login=True, autoquit=True, dry=False)
        self.assertEqual(argv, ["attach", "--appid", "42", "--game-exe", "Game.exe"])

    def test_attach_argv_umu(self):
        t = targets.Target(kind="umu", prefix=Path("/Games/my"), name="my")
        argv = targets.attach_argv(
            t, proton="/Games/proton", shared_login=False, autoquit=False, dry=True,
        )
        self.assertEqual(
            argv,
            ["attach", "--prefix", "/Games/my", "--proton", "/Games/proton",
             "--no-shared-login", "--no-autoquit", "--dry-run"],
        )

    def test_patch_argv_steam(self):
        t = targets.Target(kind="steam", prefix=Path("/x/pfx"), appid="42", name="G")
        self.assertEqual(
            targets.patch_argv(t, undo=False, dry=True),
            ["patch", "--appid", "42", "--dry-run"],
        )
        self.assertEqual(
            targets.patch_argv(t, undo=True, dry=False),
            ["unpatch", "--appid", "42"],
        )

    def test_patch_argv_umu(self):
        t = targets.Target(kind="umu", prefix=Path("/Games/my"), name="my")
        self.assertEqual(
            targets.patch_argv(t, undo=False, dry=False),
            ["patch", "--prefix", "/Games/my"],
        )


@unittest.skipUnless(gui is not None, "tkinter not importable")
class GuiSmokeTests(unittest.TestCase):
    def setUp(self):
        self.root = gui.tk.Tk()
        self.addCleanup(self.root.destroy)

    def test_job_logs_and_finishes(self):
        app = gui.App(self.root)
        with mock.patch.object(targets, "running_targets", return_value=[]), \
             mock.patch.object(targets, "known_targets", return_value=[]), \
             mock.patch.object(targets, "merge", return_value=[]), \
             mock.patch.object(gui.cli, "main", return_value=0) as m:
            app._run_job(["attach", "--appid", "42"])
            for _ in range(200):
                time.sleep(0.01)
                self.root.update_idletasks()
                app._poll()
                if not app.busy:
                    break
            self.assertFalse(app.busy)
            log_text = app.log.get("1.0", tkinter.END)
            self.assertIn("$ wandlinux attach --appid 42", log_text)
        m.assert_called_once()

    def test_no_selection_shows_info(self):
        app = gui.App(self.root)
        with mock.patch.object(tkinter.messagebox, "showinfo") as m:
            app._launch()
            m.assert_called_once()
