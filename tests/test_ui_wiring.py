"""Shared palette, media search, helper discovery and packaging regressions."""
import ast
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import downloader
import ui_theme

_REPO = pathlib.Path(__file__).resolve().parents[1]


class YoutubeTrackSearchTests(unittest.TestCase):
    def test_search_returns_selectable_video_details_without_downloading(self):
        ydl = mock.MagicMock()
        ydl.__enter__.return_value = ydl
        ydl.extract_info.return_value = {
            "entries": [
                {"id": "first", "title": "First track",
                 "channel": "Artist", "duration": 125},
                {"id": "second", "title": "Second track"},
                {"title": "Missing video id"},
            ],
        }
        with mock.patch.object(
                downloader, "_mod_yt_dlp", return_value=object()), \
                mock.patch.object(
                    downloader, "_build_youtube_dl", return_value=ydl) as build:
            results = downloader.search_tracks("artist song", limit=2)

        build.assert_called_once()
        self.assertEqual(
            ydl.extract_info.call_args.args[0],
            "ytsearch2:artist song",
        )
        self.assertFalse(ydl.extract_info.call_args.kwargs["download"])
        self.assertEqual(
            results,
            [
                {"title": "First track",
                 "url": "https://www.youtube.com/watch?v=first",
                 "uploader": "Artist", "duration": 125,
                 "provider": "youtube"},
                {"title": "Second track",
                 "url": "https://www.youtube.com/watch?v=second",
                 "uploader": "", "duration": None,
                 "provider": "youtube"},
            ],
        )

    def test_soundcloud_search_uses_scsearch_and_canonical_track_urls(self):
        ydl = mock.MagicMock()
        ydl.__enter__.return_value = ydl
        ydl.extract_info.return_value = {
            "entries": [{
                "id": "123", "title": "Cloud track",
                "user": {"username": "Cloud artist"},
                "duration": 181.5,
                "webpage_url": "https://soundcloud.com/cloud-artist/cloud-track",
            }],
        }
        with mock.patch.object(
                downloader, "_mod_yt_dlp", return_value=object()), \
                mock.patch.object(
                    downloader, "_build_youtube_dl", return_value=ydl):
            results = downloader.search_tracks(
                "cloud artist song", limit=3, provider="soundcloud")

        self.assertEqual(
            ydl.extract_info.call_args.args[0],
            "scsearch3:cloud artist song",
        )
        self.assertFalse(ydl.extract_info.call_args.kwargs["download"])
        self.assertEqual(results, [{
            "title": "Cloud track",
            "url": "https://soundcloud.com/cloud-artist/cloud-track",
            "uploader": "Cloud artist",
            "duration": 181.5,
            "provider": "soundcloud",
        }])

    def test_search_needs_a_query_and_reports_missing_yt_dlp(self):
        with mock.patch.object(downloader, "_mod_yt_dlp", return_value=None):
            self.assertEqual(downloader.search_tracks(" "), [])
            with self.assertRaisesRegex(RuntimeError, "yt-dlp"):
                downloader.search_tracks("artist song")
        with self.assertRaisesRegex(ValueError, "provider"):
            downloader.search_tracks("artist song", provider="other")


class BundleHelperSearchTests(unittest.TestCase):
    """Bundled helpers have to be found inside a PyInstaller onedir bundle.

    PyInstaller 6 collects binaries into a ``_internal`` subfolder *next to* the
    app EXE, not into the EXE's own folder. ``find_bundled_exe`` documented
    searching ``_internal`` but only ever checked ``sys._MEIPASS`` (the onefile
    extraction dir) and the EXE's folder, so a shipped
    ``_internal\\aria2c.exe`` was reported to the user as "aria2 is NOT
    installed on your system" - with the file sitting a few hundred KB away.
    """

    def _bundle_with(self, *relpaths):
        """A fake onedir bundle; returns (bundle dir, {relpath: abspath})."""
        bundle = tempfile.mkdtemp(prefix="bundle_")
        self.addCleanup(shutil.rmtree, bundle, True)
        made = {}
        for rel in relpaths:
            path = os.path.join(bundle, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("")
            made[rel] = path
        return bundle, made

    def _pretend_running_from(self, bundle):
        """Point sys.executable at the bundle and hide PATH."""
        real_executable, real_which = sys.executable, shutil.which
        sys.executable = os.path.join(bundle, "AudioDownloader.exe")
        shutil.which = lambda *_a, **_k: None  # ignore PATH for these checks
        self.addCleanup(lambda: setattr(sys, "executable", real_executable))
        self.addCleanup(lambda: setattr(shutil, "which", real_which))

    def test_the_internal_subfolder_is_searched(self):
        dirs = downloader._bundle_search_dirs()
        self.assertTrue(any(d.endswith("_internal") for d in dirs),
                        "no _internal candidate: %s" % dirs)

    def test_a_helper_in_the_internal_folder_is_found(self):
        bundle, made = self._bundle_with("_internal/aria2c.exe")
        self._pretend_running_from(bundle)
        self.assertEqual(downloader.find_bundled_exe("aria2c.exe"),
                         made["_internal/aria2c.exe"])
        self.assertEqual(downloader.get_fast_downloader_path(),
                         made["_internal/aria2c.exe"])

    def test_a_helper_next_to_the_exe_is_still_found(self):
        """The fix adds _internal; it must not have replaced the old search."""
        bundle, made = self._bundle_with("yt-dlp.exe")
        self._pretend_running_from(bundle)
        self.assertEqual(downloader.find_bundled_exe("yt-dlp.exe"),
                         made["yt-dlp.exe"])

    def test_a_missing_helper_is_still_reported_as_missing(self):
        """The negative case: the search must not resolve to a wrong path."""
        bundle, _ = self._bundle_with()
        self._pretend_running_from(bundle)
        self.assertIsNone(
            downloader.find_bundled_exe("definitely_absent.exe"))

    def test_the_search_list_has_no_repeated_folders(self):
        """The aria2 dialog prints this list, so it has to read sensibly.

        In a frozen onedir build sys._MEIPASS points at the _internal folder and
        __file__ lives inside it, so the three natural candidates collapse to
        one path and the list came out as "X, X, X".
        """
        bundle, made = self._bundle_with("_internal/aria2c.exe")
        self._pretend_running_from(bundle)
        dirs = downloader._bundle_search_dirs()
        self.assertEqual(len(dirs), len(set(dirs)), dirs)

        # And explicitly with _MEIPASS set to the same folder, as PyInstaller does.
        real = getattr(sys, "_MEIPASS", None)
        # setattr, not sys._MEIPASS = : the attribute only exists under
        # PyInstaller, so a direct assignment is an unknown-attribute error.
        setattr(sys, "_MEIPASS", os.path.join(bundle, "_internal"))
        self.addCleanup(lambda: setattr(sys, "_MEIPASS", real)
                        if real is not None else delattr(sys, "_MEIPASS"))
        dirs = downloader._bundle_search_dirs()
        self.assertEqual(len(dirs), len(set(dirs)), dirs)
        self.assertEqual(dirs[0], os.path.join(bundle, "_internal"))


class AppIconTests(unittest.TestCase):
    """The window, the .exe and the shortcuts all wear the same mark."""

    def test_the_assets_are_in_the_tree(self):
        for name in ("tune_lab.png", "tune_lab.ico"):
            path = _REPO / "assets" / name
            self.assertTrue(path.is_file(), f"{name} is missing")

    def test_windows_icon_matches_the_master_png(self):
        from PIL import Image, ImageChops
        with Image.open(_REPO / "assets/tune_lab.png") as png, \
                Image.open(_REPO / "assets/tune_lab.ico") as ico:
            self.assertEqual(ico.size, png.size)
            diff = ImageChops.difference(ico.convert("RGBA"), png.convert("RGBA"))
            self.assertIsNone(diff.getbbox(alpha_only=False))

    def test_the_packaging_uses_the_same_asset(self):
        spec = (_REPO / "UniversalAudioStudio.spec").read_text(encoding="utf-8")
        self.assertIn("icon='assets/tune_lab.ico'", spec)
        self.assertIn("('assets/tune_lab.png', '.')", spec)
        iss = (_REPO / "installer_200.iss").read_text(encoding="utf-8")
        self.assertIn("SetupIconFile=assets\\tune_lab.ico", iss)
        self.assertIn('IconFilename: "assets\\tune_lab.ico"', iss)


class ContrastTests(unittest.TestCase):
    """WCAG AA: 'sub' and 'text' pass 4.5:1 on every surface they land on.

    'sub' text sits on four different backgrounds across the app (page
    bg, content surface, sidebar, cards) and on the queue panel
    (sidebar_active) — all four must hold, per palette.
    """

    @staticmethod
    def _lum(hexstr: str) -> float:
        c = hexstr.lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))

        def lin(ch: float) -> float:
            return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4

        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)

    @classmethod
    def _ratio(cls, fg: str, bg: str) -> float:
        a, b = cls._lum(fg), cls._lum(bg)
        hi, lo = max(a, b), min(a, b)
        return (hi + 0.05) / (lo + 0.05)

    def test_sub_text_passes_aa_on_all_backgrounds(self):
        for name, pal in ui_theme.COLOR_THEMES.items():
            for bg_key in ("bg", "surface", "sidebar", "sidebar_active"):
                r = self._ratio(pal["sub"], pal[bg_key])
                self.assertGreaterEqual(
                    r, 4.5,
                    "%s: sub on %s is %.2f:1 (needs 4.5)" % (name, bg_key, r))

    def test_text_passes_aa_on_all_backgrounds(self):
        for name, pal in ui_theme.COLOR_THEMES.items():
            for bg_key in ("bg", "surface", "sidebar", "sidebar_active"):
                r = self._ratio(pal["text"], pal[bg_key])
                self.assertGreaterEqual(
                    r, 4.5,
                    "%s: text on %s is %.2f:1 (needs 4.5)" % (name, bg_key, r))


class CustomPaletteTests(unittest.TestCase):
    """The user-built palette: derivation, validation and persistence.

    No window needed - custom_palette is pure.
    """

    def test_default_custom_palette_is_complete_and_dark(self):
        pal = ui_theme.custom_palette()
        for role in ui_theme.COLOR_THEMES['TuneLab Dark']:
            self.assertIn(role, pal, "%s missing from default custom palette" % role)
        self.assertEqual(pal['mode'], 'dark')
        self.assertEqual(pal['bg'], ui_theme.COLOR_THEMES['TuneLab Dark']['bg'])

    def test_light_base_uses_light_backgrounds(self):
        pal = ui_theme.custom_palette(mode='light')
        self.assertEqual(pal['mode'], 'light')
        self.assertEqual(pal['bg'], ui_theme.COLOR_THEMES['Serika Light']['bg'])
        # A light base must not inherit the dark theme's text colour.
        self.assertNotEqual(pal['text'], ui_theme.COLOR_THEMES['TuneLab Dark']['text'])

    def test_hover_shades_are_derived_not_inherited(self):
        """Editing a base colour must move its hover with it.

        The derived hovers are why a custom palette asks for 12 colours instead
        of 17. A hover left over from the previous accent would show a pink
        button shading toward the blue it used to be.
        """
        pal = ui_theme.custom_palette({'accent': '#ff0055'})
        self.assertNotEqual(pal['accent_hover'],
                            ui_theme.COLOR_THEMES['TuneLab Dark']['accent_hover'])
        self.assertNotEqual(pal['accent_hover'], pal['accent'])
        self.assertEqual(pal['accent_hover'],
                         ui_theme._lift(pal['accent'], 0.18, pal['mode']))

    def test_every_derived_hover_follows_its_base(self):
        for base_role, hover_role in ui_theme.CUSTOM_THEME_HOVERS.items():
            pal = ui_theme.custom_palette({base_role: '#00ffaa'})
            self.assertEqual(pal[hover_role],
                             ui_theme._lift(pal[base_role], 0.18, pal['mode']),
                             "%s was not derived from %s" % (hover_role, base_role))

    def test_default_custom_palette_passes_contrast(self):
        """The starting point has to be usable as-is.

        Someone who opens the card and changes nothing must not be dropped into
        a palette that already fails - the safety story rests on seeding from
        something that passes.
        """
        self.assertEqual(ui_theme.contrast_failures(ui_theme.custom_palette()), [])
        self.assertEqual(ui_theme.contrast_failures(ui_theme.custom_palette(mode='light')), [])

    def test_seeding_from_every_preset_passes_contrast(self):
        """start_custom_from must not be able to produce a failing palette."""
        for name in ui_theme.COLOR_THEMES:
            if name == ui_theme.CUSTOM_THEME_NAME:
                continue
            src = ui_theme.COLOR_THEMES[name]
            seeded = ui_theme.custom_palette(
                {r: src[r] for r in ui_theme.CUSTOM_THEME_ROLES if r in src},
                src.get('mode') or 'dark')
            bad = ui_theme.contrast_failures(seeded)
            self.assertEqual(bad, [], "%s seeds a palette that fails: %s" % (name, bad))

    def test_contrast_failures_names_the_pair_and_ratio(self):
        pal = ui_theme.custom_palette({'text': '#111111', 'bg': '#222222'})
        bad = ui_theme.contrast_failures(pal)
        self.assertTrue(bad)
        failing = {(fg, bkey) for fg, bkey, _n, _g in bad}
        self.assertIn(('text', 'bg'), failing)
        for _fg, _bkey, need, got in bad:
            self.assertLess(got, need)

    def test_contrast_check_covers_semantics_not_just_body_text(self):
        """The report must catch an accent that sinks into the surface.

        A check looking only at body text would pass a palette whose status
        colours vanish - the same failure the curated audit guards against.
        """
        pal = ui_theme.custom_palette({'accent': '#101010'})
        failing = {(fg, bkey) for fg, bkey, _n, _g in ui_theme.contrast_failures(pal)}
        self.assertTrue(any(fg == 'accent' for fg, _ in failing), failing)

    def test_normalize_hex_accepts_both_forms_and_rejects_junk(self):
        self.assertEqual(ui_theme._normalize_hex('#ABCDEF'), '#abcdef')
        self.assertEqual(ui_theme._normalize_hex('  #abc  '), '#aabbcc')
        for junk in ('', 'red', '#12345', '#gggggg', 'blue-ish', None, 12345):
            self.assertIsNone(ui_theme._normalize_hex(junk), repr(junk))

    def test_partial_overrides_fall_back_rather_than_break(self):
        pal = ui_theme.custom_palette({'accent': '#123456'})
        self.assertEqual(pal['accent'], '#123456')
        self.assertEqual(pal['bg'], ui_theme.COLOR_THEMES['TuneLab Dark']['bg'])

    def test_invalid_override_is_ignored_not_stored(self):
        pal = ui_theme.custom_palette({'accent': 'chartreuse', 'text': '#abcdef'})
        self.assertEqual(pal['accent'], ui_theme.COLOR_THEMES['TuneLab Dark']['accent'])
        self.assertEqual(pal['text'], '#abcdef')

    def test_derived_roles_follow_their_source(self):
        for derived, (source, amount) in ui_theme.CUSTOM_DERIVED_ROLES.items():
            pal = ui_theme.custom_palette({source: '#00ffaa'})
            self.assertEqual(pal[derived],
                             ui_theme._lift(pal[source], amount, pal['mode']),
                             "%s was not derived from %s" % (derived, source))

    def test_a_hover_lifts_away_from_the_window_in_both_modes(self):
        """Hovering a card must make it stand out, never sink into the window.

        The derivation used to mix toward ``bg``, which is only "outward" when
        the window is darker than the card. Cards are commonly *lighter* than the
        window in dark mode, and there the hover came out darker than the card it
        belonged to - the row looked erased rather than pressed. Dark mode lifts
        toward white, light mode drops toward black, and both must be verifiable
        without reading the mix direction.
        """
        for mode, sign in (('dark', 1), ('light', -1)):
            for roles in ({'bg': '#101014', 'surface': '#2a2a30'},
                          {'bg': '#333338', 'surface': '#22222a'}):
                pal = ui_theme.custom_palette(roles, mode)
                self.assertNotEqual(pal['hover'], pal['surface'],
                                    "hover is invisible in %s" % mode)
                # sign +1 = must get lighter in dark mode, -1 = darker in light.
                moved = sign * (ui_theme._rel_luminance(pal['hover'])
                                - ui_theme._rel_luminance(pal['surface']))
                self.assertGreater(moved, 0,
                                   "hover did not move away from the window "
                                   "in %s mode" % mode)

    def test_every_seeded_preset_still_passes_the_contrast_report(self):
        """The lift must not trade a correct hover for an unreadable palette.

        Lifting made sidebar_active lighter, which eats into its own 'sub'
        contrast; the derived amounts are tuned against exactly this.
        """
        for name, src in ui_theme.COLOR_THEMES.items():
            seeded = ui_theme.custom_palette(
                {r: src[r] for r in ui_theme.CUSTOM_THEME_ROLES if r in src},
                src.get('mode') or 'dark')
            self.assertEqual(ui_theme.contrast_failures(seeded), [], name)

    def test_editing_a_background_role_moves_the_derived_steps(self):
        """The point of deriving them: one edit repaints all three surfaces.

        If the derivation lagged, the card border and the selected-nav fill
        would stay on the previous palette - the exact class of stale-colour
        bug the role walk was built to prevent.
        """
        pal = ui_theme.custom_palette({'surface': '#203040'}, 'dark')
        self.assertEqual(pal['hover'],
                         ui_theme._lift('#203040', ui_theme.CUSTOM_DERIVED_ROLES['hover'][1],
                                  'dark'))
        pal = ui_theme.custom_palette({'sidebar': '#301030'}, 'dark')
        self.assertEqual(
            pal['sidebar_active'],
            ui_theme._lift('#301030', ui_theme.CUSTOM_DERIVED_ROLES['sidebar_active'][1],
                     'dark'))

    def test_custom_palette_survives_a_round_trip_through_prefs(self):
        """Roles are saved raw; the palette is rebuilt from them on load."""
        roles = {'accent': '#ff0055', 'bg': '#101014'}
        pal = ui_theme.custom_palette(roles, 'dark')
        rebuilt = ui_theme.custom_palette(dict(roles), 'dark')
        self.assertEqual(pal, rebuilt)
        self.assertEqual(pal['accent_hover'], rebuilt['accent_hover'])


class CookiesFileOptionRemovalTests(unittest.TestCase):
    """The unsupported cookies-file option is removed from UI and downloads."""

    def test_downloader_no_longer_accepts_a_cookies_file_setting(self):
        self.assertNotIn("cookies_file", downloader.DEFAULT_PERF_CONFIG)
        source = "\n".join(path.read_text(encoding="utf-8")
                           for path in _REPO.glob("download*.py"))
        self.assertNotIn("cookiefile", source)
        self.assertNotIn("'--cookies'", source)


class DeferredExceptionBindingTests(unittest.TestCase):
    """A queued lambda must not close over an `except ... as e` variable.

    Python deletes that name when the except block ends. A callback running
    on a later event loop turn would raise NameError instead of reporting it.
    """

    @staticmethod
    def _modules():
        for pattern in ("ui*.py", "main.py", "download*.py", "updater.py",
                        "aep_convert.py", "library_db.py", "v3_*.py",
                        "version.py"):
            yield from _REPO.glob(pattern)

    def test_no_module_fails_to_compile(self):
        """A syntax error in any app module should fail loudly, not at runtime."""
        for path in self._modules():
            try:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
            except SyntaxError as exc:  # pragma: no cover - a real breakage
                self.fail("%s no longer compiles: %s" % (path, exc))

    def _handler_variable(self, node):
        """The name an `except ... as <name>` handler binds, if any."""
        return node.name if isinstance(node, ast.ExceptHandler) and node.name else None

    def test_no_deferred_lambda_reads_the_except_variable(self):
        """The real check, done on the syntax tree.

        `except ... as e:` unbinds ``e`` when the block ends, but a callback
        scheduled on the event loop runs on a later turn - by then the
        name is gone and the dialog raises NameError instead of appearing. The
        correct rewrite binds what it needs to a local (``err_text = ...``) and
        the lambda closes over *that*.

        Walking the AST is what makes this trustworthy: a regex cannot tell an
        ``except ... as e`` from the same words inside a comment or docstring,
        which is how the first version of this test reported its own fix as
        the bug it was guarding against.
        """
        problems = []
        for path in self._modules():
            name = path.relative_to(_REPO)
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            for handler in (n for n in ast.walk(tree)
                            if self._handler_variable(n)):
                var = self._handler_variable(handler)
                # Only the handler's own statements can reach the deferred call;
                # a nested def/lambda closes over its own locals.
                for node in ast.walk(handler):
                    if not isinstance(node, ast.Lambda):
                        continue
                    loads = {n.id for n in ast.walk(node.body)
                             if isinstance(n, ast.Name) and isinstance(
                                 n.ctx, ast.Load)}
                    if var in loads:
                        problems.append(
                            "%s:%d - a deferred lambda reads the except-variable "
                            "%r; bind the message to a local first, it is deleted "
                            "when the block ends" % (name, node.lineno, var))
        self.assertEqual([], problems, "\n".join(problems))
