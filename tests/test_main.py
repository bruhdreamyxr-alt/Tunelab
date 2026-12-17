import builtins
from pathlib import Path
import runpy
import sys
import unittest
from unittest import mock

import main


class StartupTests(unittest.TestCase):
    def test_existing_window_lookup_retries_during_startup(self):
        find_window = mock.Mock(side_effect=[None, None, 123])
        with mock.patch.object(main.time, "sleep") as sleep:
            hwnd = main._wait_for_window(
                find_window, attempts=3, interval=0.01)

        self.assertEqual(hwnd, 123)
        self.assertEqual(find_window.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_existing_window_lookup_has_a_bounded_wait(self):
        find_window = mock.Mock(return_value=None)
        with mock.patch.object(main.time, "sleep") as sleep:
            hwnd = main._wait_for_window(
                find_window, attempts=4, interval=0.01)

        self.assertIsNone(hwnd)
        self.assertEqual(find_window.call_count, 4)
        self.assertEqual(sleep.call_count, 3)

    def test_existing_instance_skips_ui_import(self):
        original_import = builtins.__import__

        def reject_ui_import(name, *args, **kwargs):
            if name in ("v3_app", "ui", "PySide6"):
                raise AssertionError("UI must not load for a second instance")
            return original_import(name, *args, **kwargs)

        with mock.patch.object(main, "_focus_running_instance", return_value=True), \
                mock.patch("builtins.__import__", side_effect=reject_ui_import):
            main.run()

    def test_only_qt_launches_even_with_an_old_shortcut(self):
        desktop = mock.Mock()
        for args in (["main.py"], ["main.py", "--classic"]):
            with self.subTest(args=args), mock.patch.object(sys, "argv", args), \
                    mock.patch.dict(sys.modules, {"v3_app": desktop, "ui": None}), \
                    mock.patch.object(main, "_focus_running_instance", return_value=False):
                main.run()
                desktop.run.assert_called_once_with()
                desktop.run.reset_mock()

    def test_ui_shortcut_uses_the_same_single_instance_launcher(self):
        shortcut = Path(main.__file__).with_name("ui.py")
        with mock.patch.object(main, "run") as launch:
            runpy.run_path(str(shortcut), run_name="__main__")
        launch.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
