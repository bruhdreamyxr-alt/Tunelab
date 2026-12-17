import builtins
import sys
import types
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
            if name == "ui":
                raise AssertionError("UI must not load for a second instance")
            return original_import(name, *args, **kwargs)

        with mock.patch.object(main, "_focus_running_instance", return_value=True), \
                mock.patch("builtins.__import__", side_effect=reject_ui_import):
            main.run()

    def test_ui_import_and_logging_follow_single_instance_check(self):
        events = []

        class FakeApp:
            def mainloop(self):
                events.append("mainloop")

        fake_ui = types.ModuleType("ui")
        fake_ui.UniversalAudioStudio = lambda: events.append("factory") or FakeApp()
        fake_ui._setup_logging = lambda: events.append("logging")

        def check_instance():
            events.append("instance-check")
            return False

        with mock.patch.object(sys, "argv", ["main.py", "--classic"]), \
                mock.patch.dict(sys.modules, {"ui": fake_ui}), \
                mock.patch.object(main, "_focus_running_instance",
                                  side_effect=check_instance):
            main.run()

        self.assertEqual(
            events, ["instance-check", "logging", "factory", "mainloop"])


if __name__ == "__main__":
    unittest.main()
