"""Desktop update workflow using deterministic fake jobs and no network."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QWidget
import v3_app
import v3_updates


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = v3_app.create_app()

    def setUp(self):
        self.enterContext(patch.object(v3_updates.updater, "is_frozen", return_value=True))
        self.enterContext(patch.object(v3_updates.updater, "self_update_supported", return_value=True))
        self.queue = QWidget()
        self.queue.busy = Mock(return_value=False)
        prefs = {}
        shell = SimpleNamespace(home=SimpleNamespace(queue=self.queue), prefs=prefs,
                                run_job=Mock(), save=prefs.__setitem__)
        self.page = v3_updates.Updates(shell)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.queue.deleteLater)

    def test_check_uses_packaged_release_and_new_skip_replaces_stale_version(self):
        self.page.shell.prefs["skipped_version"] = "9.0.0"
        self.page._check()
        self.assertTrue(self.queue.isEnabled())
        task, done, _ = self.page.shell.run_job.call_args.args
        release = {"version": "10.0.0", "download_url": "https://example.invalid/app.zip"}
        with patch.object(v3_updates.updater, "get_remote_release", return_value=release) as get, \
                patch.object(v3_updates.downloader, "check_ytdlp_update_available", return_value={}):
            done(task())
            get.assert_called_once_with(require_update_package=True)
        self.assertEqual(self.page.skip.text(), "Skip version")
        self.page.skip.click()
        self.assertEqual(self.page.shell.prefs["skipped_version"], "10.0.0")
        self.assertTrue(self.page.install.isHidden())
        self.page.skip.click()
        self.assertFalse(self.page.install.isHidden())

    def test_transfer_controls_unlock_on_failure_and_success(self):
        self.page._engine()
        self.assertFalse(self.queue.isEnabled())
        self.page._engine()
        self.page.shell.run_job.assert_called_once()
        self.page.shell.run_job.call_args.args[2]("offline")
        self.assertTrue(self.queue.isEnabled())
        self.assertFalse(self.page.busy)
        self.page._engine()
        self.assertFalse(self.queue.isEnabled())
        self.page.shell.run_job.call_args.args[1]("Updated")
        self.assertTrue(self.queue.isEnabled())
        self.assertFalse(self.page.busy)

    def test_startup_does_not_update_active_engine(self):
        self.queue.busy.return_value = True
        self.page._check(automatic=True)
        self.page.shell.run_job.call_args.args[1]((None, {"status": "update", "latest": "1"}))
        self.page.shell.run_job.assert_called_once()
        self.assertTrue(self.queue.isEnabled())

    def test_startup_update_locks_queue_until_engine_finishes(self):
        self.page._check(automatic=True)
        self.page.shell.run_job.call_args.args[1]((None, {"status": "update", "latest": "1"}))
        self.assertEqual(self.page.shell.run_job.call_count, 2)
        self.assertFalse(self.queue.isEnabled())
        self.page.shell.run_job.call_args.args[1]("Updated")
        self.assertTrue(self.queue.isEnabled())
