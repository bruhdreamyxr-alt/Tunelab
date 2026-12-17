"""Themed widgets and app methods lifted out of ui.py.

Two things live here, both moved to keep ui.py under the 6000-line guard the
module-split tests enforce:

* ``_QueueRowList`` - the queue's themed stand-in for the old raw tk.Listbox.
* ``build_update_banner`` - the inline update offer row.
* ``UiSplitsMixin`` - app methods that are self-contained (own dialogs and
  workers, no page-build state) and so moved verbatim: the self-update flow,
  the custom-colours card builder and the studio export worker. They stay
  methods - the mixin is mixed into UniversalAudioStudio - so every call site
  and command= reference in ui.py resolves unchanged.
"""
import logging
import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, cast

import customtkinter as ctk

import downloader
from ui_theme import UITheme, _on_color, custom_palette

logger = logging.getLogger(__name__)


def _shorten_release_notes(body, limit=400):
    """Trim release notes for the banner expander; the full text stays.

    Keeps whole lines under *limit* characters and marks the cut, so a long
    changelog shows its headline items without pushing the banner down the
    page. The expander still shows the untrimmed body on demand.
    """
    text = str(body or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit("\n", 1)[0].strip()
    if not cut:
        cut = text[:limit].strip()
    return cut + "\n... (full notes on the Release page)"


def build_update_banner(parent, palette, local_ver: str, remote_ver: str,
                        on_accept=None, on_later=None, on_skip=None,
                        release_notes="") -> tuple:
    """Fill *parent* with a themed update card and return its action buttons.

    Lives here rather than on the app because it is widget construction with no
    app state in it: given a parent and a palette it makes the update card and
    hands the caller the action buttons so it can wire and style them.

    Why a banner and not a modal: an "update available" dialog interrupts
    whatever the user was doing to ask a question they did not raise, and the
    answer only mattered because the question was a button. Inline, the same
    choice waits without blocking - someone mid-download can finish first.

    The text states only what is always true: installing closes the app and
    relaunches it. Whether Windows shows an admin prompt depends on where the
    app is installed (per-user installs need none), and the confirmation
    dialog the button leads to spells that out for this machine.

    *on_skip* adds a third "Skip this version" answer: declining a
    version should silence it until a newer one ships, not re-ask
    every launch. *release_notes* feeds an inline "What's new"
    expander so the user is not asked to update blind.
    """
    surface = palette.get("surface", UITheme.SURFACE_BG)
    border = palette.get("hover", UITheme.SIDEBAR_HOVER)
    accent = palette.get("accent", UITheme.COLOR_PRIMARY)
    card = ctk.CTkFrame(
        parent, fg_color=surface, corner_radius=UITheme.RADIUS_MD,
        border_width=1, border_color=border)
    setattr(card, "_theme_roles", {
        "fg_color": "surface", "border_color": "hover"})
    # Keep a real packed child in the permanent banner frame so an offer
    # cannot silently collapse to an empty strip.
    card.pack(fill="x", padx=12, pady=(8, 0))

    content = ctk.CTkFrame(card, fg_color="transparent")
    content.pack(fill="x", padx=16, pady=12)

    ctk.CTkLabel(
        content, text="UPDATE AVAILABLE",
        font=UITheme.F(10, "bold"), anchor="w",
        text_color=accent,
    ).pack(anchor="w")
    title = ctk.CTkLabel(
        content, text=f"TuneLab {remote_ver} is ready",
        font=UITheme.F(14, "bold"), anchor="w", justify="left",
        wraplength=900, text_color=palette.get("text", "#ecf0f1"))
    setattr(title, "_theme_roles", {"text_color": "text"})
    title.pack(fill="x", anchor="w", pady=(2, 0))
    summary = ctk.CTkLabel(
        content,
        text=f"Installed version: {local_ver}. Installing closes and "
             "relaunches TuneLab.",
        font=UITheme.F(11), anchor="w", justify="left", wraplength=1000,
        text_color=palette.get("sub", "#95a5a6"))
    setattr(summary, "_theme_roles", {"text_color": "sub"})
    summary.pack(fill="x", anchor="w", pady=(2, 0))

    notes_box = None
    notes_lbl = None
    notes_btn = None
    if str(release_notes or "").strip():
        full = str(release_notes).strip()
        preview = _shorten_release_notes(full)
        notes_box = ctk.CTkFrame(content, fg_color="transparent")
        notes_box.pack(fill="x", pady=(8, 0))
        notes_lbl = ctk.CTkLabel(
            notes_box, text=preview, font=UITheme.F(10),
            anchor="w", justify="left", wraplength=1000,
            text_color=palette.get("sub", "#95a5a6"))
        setattr(notes_lbl, "_theme_roles", {"text_color": "sub"})
        notes_lbl.pack(fill="x", anchor="w")

    actions = ctk.CTkFrame(content, fg_color="transparent")
    actions.pack(fill="x", pady=(10, 0))

    later = ctk.CTkButton(actions, text="Later", width=76,
                          command=on_later or (lambda: None))
    later.pack(side="right", padx=(8, 0))

    skip = None
    if on_skip is not None:
        skip = ctk.CTkButton(actions, text="Skip this version", width=130,
                             command=on_skip)
        skip.pack(side="right", padx=(8, 0))

    now = ctk.CTkButton(actions, text="Update now", width=120,
                        command=on_accept or (lambda: None))
    now.pack(side="right")

    if notes_box is not None and notes_lbl is not None:
        full = str(release_notes).strip()
        preview = _shorten_release_notes(full)
        state = {"open": False}

        def _toggle():
            state["open"] = not state["open"]
            if state["open"]:
                notes_lbl.configure(text=full)
                notes_btn.configure(text="Hide release notes")
            else:
                notes_lbl.configure(text=preview)
                notes_btn.configure(text="Release notes")

        notes_btn = ctk.CTkButton(
            notes_box, text="Release notes", width=112, height=24,
            font=UITheme.F(10), command=_toggle, fg_color="transparent",
            hover_color=palette.get("hover", UITheme.SIDEBAR_HOVER),
            text_color=accent, border_width=0)
        setattr(notes_btn, "_theme_roles", {
            "hover_color": "hover", "text_color": "accent"})
        notes_btn.pack(anchor="w", pady=(4, 0))

    if skip is not None:
        return now, later, skip
    return now, later


def hide_scrollbar_until_hover(bar, fill: str, handle: str, accent: str) -> None:
    """Keep a CTkScrollbar permanently invisible while staying functional.

    The scrollbar keeps its grid cell and all bindings so wheel scrolling
    (bound to the canvas by CustomTkinter) keeps working, but the bar and
    its handle are painted in the well's fill colour so they are never
    visible - no hover reveal, no handle, nothing.

    Nothing is unbound and no geometry changes: the widget keeps its grid
    cell and all its bindings, so it still scrolls while invisible - only
    the pixels are withheld.

    The colours are cached on the bar so a later theme repaint refreshes
    them. Lives here rather than on the app because it is widget styling
    with no app state in it.
    """
    try:
        bar.configure(fg_color=fill, button_color=fill,
                      button_hover_color=handle)
        setattr(bar, "_sb_fill", fill)
        setattr(bar, "_sb_handle", handle)
        setattr(bar, "_sb_accent", accent)

        def _show(_event=None):
            try:
                bar.configure(button_color=getattr(bar, "_sb_handle", handle))
            except Exception:
                pass

        def _hide(_event=None):
            try:
                bar.configure(button_color=getattr(bar, "_sb_fill", fill))
            except Exception:
                pass

        setattr(bar, "_sb_hover_handlers", (_show, _hide))

        if not getattr(bar, "_sb_bound", False):
            bar._canvas.bind("<Enter>", _show, add="+")
            bar._canvas.bind("<Leave>", _hide, add="+")
            bar._sb_bound = True
    except Exception:
        pass


class _QueueRowList(ctk.CTkScrollableFrame):
    """Themed stand-in for the queue's raw ``tk.Listbox``.

    Speaks the small subset of the Listbox API that
    ``_rebuild_queue_list`` and friends use (``size``/``insert``/
    ``delete``/``get``/``itemconfig``/``curselection``), so the refresh
    logic — in-place row updates instead of a full rebuild on every
    progress tick — is unchanged. Rows are CTk labels, so they follow the
    active palette like every other widget; the old tk.Listbox sat
    entirely outside the theme walker and kept hardcoded dark rows after
    switching to a Light theme.
    """

    def __init__(self, master, palette=None, **kwargs):
        # Plain attributes first: CTkFrame.__init__ may re-configure itself
        # through the override below, which touches them.
        pal = dict(palette or {})
        self._labels: list[str] = []
        self._rows: list[Any] = []
        self._overrides: dict[int, str] = {}  # per-row text_color (placeholder)
        self._selected: int | None = None
        self._select_all_mode: bool = False
        self.on_selection_change = None
        self._row_fg = pal.get("text", "#ecf0f1")
        self._sel_bg = pal.get("accent", "#3498db")
        self._sel_fg = _on_color(
            self._sel_bg, pal.get("text", "#ecf0f1"), pal.get("bg", "#1e1e24"))
        super().__init__(
            master,
            # The page is a surface card; filling this with the same color would
            # make its own corner notches paint themselves invisible, and it read
            # as a flat ring instead of a well. The window background color sinks
            # it into the card and the notches pick up the page's surface.
            fg_color=pal.get("bg", "#1e1e24"),
            corner_radius=UITheme.RADIUS_LG,
            border_width=UITheme.BORDER_W,
            border_color=pal.get("hover", "#34495e"),
            **kwargs,
        )
        # Let the theme walker repaint the panel like any other widget.
        setattr(self, "_theme_roles", {"fg_color": "bg",
                                       "border_color": "hover"})

    # --- Listbox-compatible API (the only surface ui.py uses) ------

    def size(self) -> int:
        return len(self._labels)

    def get(self, index: int) -> str:
        return self._labels[index] if 0 <= index < len(self._labels) else ""

    def insert(self, index, text: str) -> None:
        # Only append semantics are used (always called with tk.END).
        i = len(self._labels)
        self._labels.append(text)
        row = ctk.CTkLabel(
            self,
            text=text,
            font=UITheme.F(11),
            anchor="w",
            corner_radius=UITheme.RADIUS_MD,
            fg_color="transparent",
            text_color=self._row_fg,
            cursor="hand2",
        )
        row.pack(fill="x", padx=6, pady=1)
        row.bind("<Button-1>", lambda e, idx=i: self._select(idx))
        self._rows.append(row)

    def delete(self, first, last=None) -> None:
        # Listbox semantics: the only call shape is delete(0, tk.END).
        for row in self._rows:
            row.destroy()
        self._rows.clear()
        self._labels.clear()
        self._overrides.clear()
        self._selected = None
        self._select_all_mode = False

    def itemconfig(self, index, **kwargs) -> None:
        if not isinstance(index, int) or not (0 <= index < len(self._rows)):
            return
        if "text" in kwargs:
            self._labels[index] = str(kwargs["text"])
            # Real content replaces any placeholder styling on the row.
            self._overrides.pop(index, None)
            self._rows[index].configure(text=self._labels[index])
        if "foreground" in kwargs:
            self._overrides[index] = str(kwargs["foreground"])
        self._paint(index)

    def curselection(self):
        if self._select_all_mode:
            return tuple(range(len(self._labels)))
        return () if self._selected is None else (self._selected,)

    # --- theming ---------------------------------------------------

    def configure(self, cnf=None, **kwargs):
        """Accept CTk options plus the legacy Listbox theming keys
        (bg/fg/selectbackground/selectforeground) the theme pass uses."""
        data = dict(cnf or {})
        data.update(kwargs)
        for old, attr in (("fg", "_row_fg"),
                          ("selectbackground", "_sel_bg"),
                          ("selectforeground", "_sel_fg")):
            if old in data:
                setattr(self, attr, data.pop(old))
        if "bg" in data:
            data["fg_color"] = data.pop("bg")
        if data:
            super().configure(**data)
        for i in range(len(self._rows)):
            self._paint(i)

    config = configure

    def _select(self, index: int) -> None:
        if not (0 <= index < len(self._labels)):
            return
        prev, self._selected = self._selected, index  # browse: click selects
        if prev is not None and prev != index:
            self._paint(prev)
        self._paint(index)
        self._notify_selection_change()

    def select_set(self, index: int) -> None:
        """Move the highlight without a click - the listbox spelling."""
        self._select(index)

    def select_all(self) -> None:
        self._select_all_mode = True
        self._selected = None
        for i in range(len(self._rows)):
            self._paint(i)
        self._notify_selection_change()
        try:
            self.update_idletasks()
        except Exception:
            pass

    def select_clear(self) -> None:
        self._select_all_mode = False
        self._selected = None
        for i in range(len(self._rows)):
            self._paint(i)
        self._notify_selection_change()

    def _notify_selection_change(self) -> None:
        if self.on_selection_change is not None:
            self.on_selection_change()

    def _paint(self, i: int) -> None:
        if not (0 <= i < len(self._rows)):
            return
        if self._select_all_mode or i == self._selected:
            self._rows[i].configure(
                fg_color=self._sel_bg, text_color=self._sel_fg)
        elif i in self._overrides:
            self._rows[i].configure(
                fg_color="transparent", text_color=self._overrides[i])
        else:
            self._rows[i].configure(
                fg_color="transparent", text_color=self._row_fg)


class UiSplitsMixin:
    """Self-contained app methods moved out of ui.py to keep it under 6000 lines.

    Each one owns its own dialogs and worker threads and touches no state from
    the page-build pipeline, so mixing this into the app class is behaviourally
    identical to leaving the definitions in ui.py - every ``self.`` reference
    and ``command=self.method`` call site keeps resolving, and no test scrapes
    these bodies from ui.py's source.

    The names below are the app attributes and methods these bodies borrow;
    declaring them (as Any, since the app is untyped) is what lets a type
    checker see inside the mixin. Annotating ``self`` with the app class
    instead would be the neater trick, but pyright rejects it: a parameter
    type must be a supertype of the class it is declared in, and the app is a
    *subtype* of this mixin. Assignments to new names (the swatch rows, the
    mode entry) need no declaration.
    """

    after: Any
    _show_info_dialog: Any
    _show_warning_dialog: Any
    _show_error_dialog: Any
    _show_success_dialog: Any
    _set_pref: Any
    _prefs: Any
    _check_macos_update: Any
    _do_self_restart: Any
    _start_worker: Any
    update_dl_status: Any
    show_toast: Any
    _settings_card: Any
    settings_scroll: Any
    tab_aep: Any
    aep_src_path: Any
    aep_src_lbl: Any
    aep_src_ver_lbl: Any
    aep_year_var: Any
    aep_target_help: Any
    aep_compatibility_note: Any
    aep_dest_lbl: Any
    aep_convert_btn: Any
    aep_progress: Any
    aep_busy: Any
    _show_error_dialog: Any
    _CUSTOM_START_THEMES: Any
    _CUSTOM_ROLE_GROUPS: Any
    _on_custom_start: Any
    _on_custom_mode: Any
    _commit_custom_hex: Any
    _refresh_custom_theme_ui: Any
    reset_custom_palette: Any
    _style_option_menu: Any
    _style_button: Any
    _custom_mode: Any
    _custom_roles: Any
    set_custom_role: Any
    studio_file_path: Any
    btn_export: Any
    update_studio_progress: Any
    sp_sld: Any
    rv_sld: Any
    _ensure_ffmpeg: Any

    def _app_update_btn_set(self, **kwargs) -> None:
        """Touch the old Speed-tab app-update button if one exists.

        The Update Center is the only surface that updates the app now, so
        the button is gone; these flows keep working (and would decorate a
        button again if some build still had one) through this guard.
        """
        btn = getattr(self, "app_update_btn", None)
        if btn is not None:
            try:
                btn.configure(**kwargs)
            except Exception:
                pass

    def check_for_app_updates(self):
        """Check the remote manifest and trigger an in-place self-update."""
        import updater  # local module
        from version import __version__ as local_ver

        if not updater.is_frozen():
            self._show_info_dialog(
                "Update Unavailable",
                "Self-update only works in the packaged app.\n\n"
                "You are running from source (python ui.py), so there is no\n"
                "EXE to update. Build and run the .exe to use app updates.",
            )
            return

        if not updater.self_update_supported():
            # macOS: the app cannot replace itself here, but it can still report
            # that a newer version exists and take the user to the download.
            self._check_macos_update()
            return

        self._app_update_btn_set(state="disabled", text="Checking...")
        self.update_dl_status("Checking for app updates...", "#3498db")

        def worker():
            try:
                info = updater.get_remote_update_info()
            except Exception:
                info = None

            if not info or not info.get("version") or not info.get("download_url"):
                self.after(0, lambda: self.update_dl_status("Could not reach update server.", "#e74c3c"))
                self.after(0, lambda: self._app_update_btn_set(state="normal", text="Check for App Updates"))
                self.after(0, lambda: self.show_toast("No update information available right now.", "warning"))
                return

            remote_ver = info["version"]
            dl_url = info["download_url"]

            if not updater.is_newer_version(remote_ver):
                self.after(0, lambda: self.show_toast(f"You already have the latest version ({local_ver}).", "success"))
                self.after(0, lambda: self._app_update_btn_set(state="normal", text="Check for App Updates"))
                return


            # Update available -- confirm with the user. The install note tells
            # the truth about the UAC prompt: updater.launch_updater only needs
            # elevation when the install directory is not writable (a per-user
            # install updates with no prompt at all).
            install_dir = os.path.dirname(os.path.abspath(sys.executable))
            probe = os.path.join(install_dir, "_update_probe.tmp")
            try:
                with open(probe, "w", encoding="utf-8") as fh:
                    fh.write("probe")
                os.remove(probe)
                needs_admin = False
            except OSError:
                needs_admin = True
            install_note = (
                "The app will close automatically when the update is ready, "
                "then relaunch itself.\n\n"
                + (
                    "Because this app is installed under 'C:\\Program Files', "
                    "Windows will show an admin (UAC) prompt when installing. "
                    "Click Yes, and the app will update and relaunch "
                    "automatically."
                    if needs_admin else
                    "The app will update and relaunch automatically."
                )
            )
            msg = (
                f"A new version is available:\n\n"
                f"  Current: {local_ver}\n"
                f"  Latest:  {remote_ver}\n\n"
                f"Do you want to download and install it now?\n"
                f"{install_note}"
            )

            import threading
            confirm_event = threading.Event()
            confirm_result = {"val": False}

            def _ask_user():
                confirm_result["val"] = messagebox.askyesno("Update Available", msg)
                confirm_event.set()   # Signal only after the user has answered.

            self.after(0, lambda: self.update_dl_status(f"Update available (v{remote_ver}). Confirming...", "#f39c12"))
            self.after(0, _ask_user)

            # Block the worker thread until the dialog closes (or times out).
            confirm_event.wait(timeout=120)
            result = confirm_result["val"] if confirm_event.is_set() else False

            if not result:
                # User declined (or timed out).
                self.after(0, lambda: self._app_update_btn_set(state="normal", text="Check for App Updates"))
                return

            self.after(0, lambda: self.update_dl_status(f"Downloading update v{remote_ver}...", "#3498db"))

            # Download the new EXE.
            new_exe_path = updater.download_update(dl_url)
            if not new_exe_path:
                self.after(0, lambda: self.update_dl_status("Download failed. Please try again.", "#e74c3c"))
                self.after(0, lambda: self._show_error_dialog("Update Error", "Failed to download the update."))
                self.after(0, lambda: self._app_update_btn_set(state="normal", text=f"Update to v{remote_ver}"))
                return

            old_exe_path = sys.executable
            parent_pid = os.getpid()

            self.after(0, lambda: self.update_dl_status("Update downloaded. Installing...", "#f39c12"))

            launched = updater.launch_updater(
                old_exe_path,
                new_exe_path,
                parent_pid,
                # Pass the app exe so the updater relaunches it after installing.
                extra_args=[old_exe_path],
            )

            if not launched:
                self.after(0, lambda: self._show_error_dialog(
                    "Update Not Installed",
                    "Could not start the updater.\n\n"
                    "Either updater_cli.exe is missing, or admin permission "
                    "was declined when Windows asked."))
                self.after(0, lambda: self._app_update_btn_set(state="normal", text="Check for App Updates"))
                return

            # The updater will replace the EXE and we exit so the file can be replaced.
            self.after(0, lambda: self.update_dl_status("Update installed. Restarting...", "#27ae60"))
            self.after(500, lambda: self._do_self_restart())


        self._start_worker(worker)

    def _build_custom_theme_card(self) -> ctk.CTkFrame:
        """The 'Custom colors' card: pick each role, watch contrast as you go."""
        card = self._settings_card(self.settings_scroll, "Custom colors")
        card.pack(fill="x", padx=0, pady=(0, 8))
        pal = getattr(self, "_palette", {}) or {}

        intro = ctk.CTkLabel(
            card,
            # One sentence, no paragraph: this card sits under the theme dropdown
            # and says what it does and what it will not ask about. The long
            # version explained the derivation, which the copy no longer needs
            # to carry - the derived shades simply stay in step by themselves.
            text="Start from a preset, then adjust. Hover shades follow your "
                 "colours automatically.",
            font=UITheme.F(11), anchor="w", wraplength=660, justify="left",
            text_color=pal.get("sub", "#95a5a6"),
        )
        intro.pack(fill="x", padx=16, pady=(0, 10))
        setattr(intro, "_theme_roles", {"text_color": "sub"})

        # Start-from row. Seeding beats starting from blank: a user who picks a
        # preset wants those colours, not an empty grid to fill in. One control,
        # not two. This used to be a dropdown plus a separate
        # "Use this palette" button, which asked for a confirmation that had
        # nothing to confirm: picking a preset to start from is not a proposal.
        # Selecting one now seeds it directly, like every other dropdown here.
        start_row = ctk.CTkFrame(card, fg_color="transparent")
        start_row.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(start_row, text="Copy from:", font=UITheme.F(11),
                     anchor="w").pack(side="left")
        self._custom_start_menu = ctk.CTkOptionMenu(
            start_row, values=list(self._CUSTOM_START_THEMES),
            command=self._on_custom_start, width=190,
        )
        self._custom_start_menu.set("TuneLab Dark")
        self._custom_start_menu.pack(side="left", padx=(8, 0))
        self._style_option_menu(self._custom_start_menu)

        # One swatch row per editable role. The swatch is a button rather than a
        # label so the whole row is a pointer target; the hex entry beside it
        # makes every role reachable without a mouse at all.
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=(0, 6))
        self._custom_swatch_rows = {}
        row_index = 0
        for title, roles in self._CUSTOM_ROLE_GROUPS:
            head = ctk.CTkLabel(grid, text=title, font=UITheme.F(11, "bold"),
                                anchor="w")
            head.grid(row=row_index, column=0, columnspan=3, sticky="w",
                      pady=(6, 2))
            setattr(head, "_theme_roles", {"text_color": "text"})
            row_index += 1
            for role in roles:
                label = ctk.CTkLabel(grid, text=role, font=UITheme.F(11),
                                     anchor="w", width=110)
                label.grid(row=row_index, column=0, sticky="w")
                setattr(label, "_theme_roles", {"text_color": "sub"})
                swatch = ctk.CTkButton(
                    grid, text="", width=54, height=UITheme.H_XS,
                    command=lambda r=role: self._pick_custom_role(r),
                )
                swatch.grid(row=row_index, column=1, padx=(0, 6))
                value = ctk.CTkEntry(grid, width=92)
                value.grid(row=row_index, column=2, sticky="w")
                value.bind("<Return>", lambda e, r=role: self._commit_custom_hex(r))
                value.bind("<FocusOut>",
                           lambda e, r=role: self._commit_custom_hex(r))
                self._custom_swatch_rows[role] = (label, swatch, value)
                row_index += 1
        grid.grid_columnconfigure(2, weight=1)

        # Displayed capitalised, stored lowercase: the mode key is compared
        # against 'light' in custom_palette and is written to prefs as-is.
        self._custom_mode_var = tk.StringVar(
            value=self._custom_mode.capitalize())
        mode_row = ctk.CTkFrame(card, fg_color="transparent")
        mode_row.pack(fill="x", padx=16, pady=(0, 12))

        mode_menu = ctk.CTkOptionMenu(
            mode_row, values=["Dark", "Light"],
            variable=self._custom_mode_var, command=self._on_custom_mode,
            width=104,
        )
        mode_menu.pack(side="left")
        self._custom_mode_menu = mode_menu
        self._style_option_menu(mode_menu)
        reset_btn = ctk.CTkButton(
            mode_row, text="Reset", width=88, height=UITheme.H_XS,
            font=UITheme.F(11),
            command=lambda: self.reset_custom_palette(
                self._custom_mode_menu.get().lower()),
        )
        # Named *_btn rather than `reset`: tests/test_download_queue.py scans
        # ui.py for `x = self._queue_manager` aliases and then any `x.<attr>`
        # in the file, so a local named `reset` here would make the queue-alias
        # sweep read this button's .pack as queue API.
        reset_btn.pack(side="left", padx=(8, 0))
        self._style_button(reset_btn, "ghost")

        self._refresh_custom_theme_ui()
        return card

    def _pick_custom_role(self, role: str):
        """Open the OS colour chooser for *role*, then apply the result."""
        from tkinter import colorchooser
        current = custom_palette(self._custom_roles,
                                 self._custom_mode).get(role, "#000000")
        # cast, not self: the chooser wants a real Tk Misc, and the checker
        # cannot see that this mixin only ever runs on the app window.
        chosen = colorchooser.askcolor(color=current, parent=cast(tk.Misc, self),
                                       title="Pick %s" % role)
        if chosen and chosen[1]:
            self.set_custom_role(role, chosen[1])

    def export_studio_track(self):
        if not self.studio_file_path:
            self._show_warning_dialog("File Missing", "Please select an audio file first.")
            return

        original_name = os.path.splitext(os.path.basename(self.studio_file_path))[0]
        default_output_name = f"{original_name} - Slowed + Reverb.mp3"

        dest = filedialog.asksaveasfilename(
            initialfile=default_output_name,
            defaultextension=".mp3",
            filetypes=[("MP3 Audio file", "*.mp3")],
            title="Export Remix Output Target"
        )
        if not dest:
            return

        self.btn_export.configure(text="Rendering...", state="disabled")
        self._style_button(self.btn_export, "secondary", icon="download")
        self.update_studio_progress(0.0)

        # Capture widget values on the main thread before starting the worker.
        _src = self.studio_file_path
        _speed = float(self.sp_sld.get())
        _reverb = float(self.rv_sld.get())

        def run_export():
            temp_wav = dest + ".temp.wav"
            try:
                self.update_studio_progress(0.1)
                audio, sr = downloader.process_studio_dsp(_src, _speed, _reverb)

                if audio is not None:
                    self.update_studio_progress(0.4)
                    try:
                        import soundfile as sf
                    except Exception:
                        self.after(0, lambda: self._show_error_dialog(
                            "Missing Dependency",
                            "The required package 'soundfile' is not installed.\n\n"
                            "Install it in your environment with:\n    python -m pip install soundfile\n\n"
                            "Then retry the export."
                        ))
                        return
                    sr_value = sr if sr is not None else 44100
                    sr_int = int(sr_value)
                    sf.write(temp_wav, audio.T, sr_int, subtype='PCM_16')


                    self.update_studio_progress(0.7)

                    ffmpeg_bin = self._ensure_ffmpeg()
                    if not ffmpeg_bin:
                        raise RuntimeError(
                            "ffmpeg was not found. Install ffmpeg or place ffmpeg.exe "
                            "next to the app to export the studio remix."
                        )
                    cmd = [
                        ffmpeg_bin, "-y",
                        "-i", temp_wav,
                        "-threads", "0",
                        "-preset", "ultrafast",
                        "-c:a", "libmp3lame",
                        "-q:a", "2",
                        dest
                    ]

                    completed = subprocess.run(cmd, **downloader._no_window_kwargs())
                    if completed.returncode != 0:
                        raise RuntimeError(
                            f"ffmpeg failed with exit code {completed.returncode}."
                        )
                    self.update_studio_progress(1.0)
                    self.after(0, lambda: self._show_success_dialog(
                        "Export complete",
                        f"Saved {os.path.basename(dest)}",
                        detail=dest))
                else:
                    self.update_studio_progress(0.0)
                    self.after(0, lambda: self._show_error_dialog(
                        "Export Failed", "The audio could not be processed."))
            except Exception as e:
                self.update_studio_progress(0.0)
                self.after(0, lambda err=e: self._show_error_dialog(
                    "Export Interrupted", "The export failed.", detail=str(err)))
            finally:
                if os.path.exists(temp_wav):
                    try:
                        os.remove(temp_wav)
                    except Exception:
                        logger.debug("Failed to remove temp wav", exc_info=True)
                self.after(0, self._studio_export_finished)

        self._start_worker(run_export)

    def _studio_export_finished(self):
        self.btn_export.configure(text="Export Remix", state="normal")
        self._style_button(self.btn_export, "primary", icon="download")

    # --- AEP Version Converter (TAB: 'aep') ---
    def build_aep_view(self):
        """File card, target-year card, destination + Convert.

        Accepts .aep projects and .ffx animation presets (aep_convert
        dispatches on the extension). The page is deliberately plain data
        flow: pick a file (which reads and shows the AE version that saved
        it), pick a target year
        (2020-2026 radio chips), confirm the auto-named destination, press
        Convert. The heavy work runs on a worker thread via _start_worker;
        every widget touch afterwards goes through after(0, ...) because Tk
        widgets may only be touched on the main thread.
        """
        self.aep_src_path = ""
        self.aep_src_paths = []
        self.aep_src_versions = []
        self._aep_selection_generation = 0
        self._aep_versions_complete = False
        self.aep_src_lbl_version = ""
        self.aep_busy = False
        import aep_convert  # local module; py_aep itself remains optional
        import tkinter as tk

        scroll = ctk.CTkScrollableFrame(self.tab_aep, fg_color="transparent")
        scroll.pack(fill="both", expand=True,
                    padx=UITheme.RADIUS_CARD, pady=UITheme.RADIUS_CARD)

        # Source file card.
        src_card = self._settings_card(scroll, "1. Choose a project or preset")
        self.aep_src_card = src_card
        src_card.pack(fill="x", padx=0, pady=(0, 8))
        src_help = ctk.CTkLabel(
            src_card,
            text="Select an After Effects project (.aep) or animation preset "
                 "(.ffx). Add files in one or more selections.",
            font=UITheme.F(11), anchor="w", wraplength=640, justify="left",
            text_color=(getattr(self, "_palette", {}) or {}).get(
                "sub", "#95a5a6"),
        )
        setattr(src_help, "_theme_roles", {"text_color": "sub"})
        src_help.pack(fill="x", padx=16, pady=(0, 8))
        row = ctk.CTkFrame(src_card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 4))
        self.aep_src_lbl = ctk.CTkLabel(
            row, text="No files selected",
            font=UITheme.F(12), anchor="w",
            wraplength=440, justify="left",
            text_color=(getattr(self, "_palette", {}) or {}).get(
                "sub", "#95a5a6"))
        setattr(self.aep_src_lbl, "_theme_roles", {"text_color": "sub"})
        self.aep_src_lbl.pack(side="left", fill="x", expand=True)
        file_actions = ctk.CTkFrame(src_card, fg_color="transparent")
        file_actions.pack(fill="x", padx=16, pady=(2, 4))
        browse = ctk.CTkButton(file_actions, text="Add files", width=100,
                               command=self.browse_aep_file)
        self.aep_browse_btn = browse
        browse.pack(side="right", padx=(6, 0))
        self._style_button(browse, "secondary")
        clear = ctk.CTkButton(
            file_actions, text="Clear selection", width=115, state="disabled",
            command=self.clear_aep_files,
        )
        self.aep_clear_files_btn = clear
        clear.pack(side="right", padx=(0, 6))
        self._style_button(clear, "secondary")
        self.aep_src_ver_lbl = ctk.CTkLabel(
            src_card, text="The source version will be detected automatically.",
            font=UITheme.F(11), anchor="w", wraplength=640, justify="left",
            text_color=(getattr(self, "_palette", {}) or {}).get(
                "sub", "#95a5a6"))
        setattr(self.aep_src_ver_lbl, "_theme_roles", {"text_color": "sub"})
        self.aep_src_ver_lbl.pack(fill="x", padx=16, pady=(0, 12))
        self._bind_responsive_wraplength(
            src_card, src_help, self.aep_src_ver_lbl)

        # Target year card: radio chips, defaulting to the newest.
        tgt_card = self._settings_card(
            scroll, "2. Choose the target After Effects version")
        self.aep_target_card = tgt_card
        tgt_card.pack(fill="x", padx=0, pady=(0, 8))
        target_help = ctk.CTkLabel(
            tgt_card,
            text="Choose a source file to check target compatibility.",
            font=UITheme.F(11), anchor="w", wraplength=640,
            justify="left",
            text_color=(getattr(self, "_palette", {}) or {}).get(
                "sub", "#95a5a6"))
        setattr(target_help, "_theme_roles", {"text_color": "sub"})
        target_help.pack(fill="x", padx=16, pady=(0, 8))
        self.aep_target_help = target_help
        self.aep_year_var = tk.IntVar(value=2026)
        chips = ctk.CTkFrame(tgt_card, fg_color="transparent")
        chips.pack(fill="x", padx=16, pady=(0, 12))
        self.aep_year_buttons = []
        palette = getattr(self, "_palette", {}) or {}
        for i, _yr in enumerate(sorted(aep_convert.TARGET_VERSIONS)):
            rb = ctk.CTkRadioButton(
                chips, text=str(_yr), variable=self.aep_year_var,
                value=_yr, command=self._on_aep_year_change,
                width=72, height=28, radiobutton_width=16,
                radiobutton_height=16,
                fg_color=palette.get("accent", UITheme.COLOR_PRIMARY),
                hover_color=palette.get("accent_hover", UITheme.COLOR_PRIMARY),
                border_color=palette.get("sub", UITheme.COLOR_GRAY),
                text_color=palette.get("text", "#ecf0f1"),
                text_color_disabled=palette.get("sub", UITheme.COLOR_GRAY))
            setattr(rb, "_theme_roles", {
                "fg_color": "accent",
                "hover_color": "accent_hover",
                "border_color": "sub",
                "text_color": "text",
                "text_color_disabled": "sub",
            })
            rb.grid(row=i // 4, column=i % 4, padx=(0, 8), pady=(0, 4),
                    sticky="w")
            self.aep_year_buttons.append((_yr, rb))
        self.aep_best_effort_var = tk.BooleanVar(value=False)
        best_effort_toggle = ctk.CTkCheckBox(
            tgt_card,
            text="Allow best-effort downgrades across format changes",
            variable=self.aep_best_effort_var,
            command=self._on_aep_best_effort_change,
            text_color=palette.get("text", "#ecf0f1"))
        setattr(best_effort_toggle, "_theme_roles", {"text_color": "text"})
        best_effort_toggle.pack(anchor="w", padx=16, pady=(0, 8))
        self.aep_best_effort_toggle = best_effort_toggle
        compatibility_note = ctk.CTkLabel(
            tgt_card,
            text="Best-effort mode only changes version/format stamps; it "
                 "does not migrate newer project structures or features. "
                 "The target may fail to open the result. Test a converted "
                 "copy in After Effects; your original stays untouched.",
            font=UITheme.F(11), anchor="w", wraplength=640, justify="left",
            text_color=palette.get("warning", UITheme.COLOR_WARNING))
        setattr(compatibility_note, "_theme_roles", {"text_color": "warning"})
        compatibility_note.pack(fill="x", padx=16, pady=(0, 12))
        self.aep_compatibility_note = compatibility_note
        self._bind_responsive_wraplength(
            tgt_card, target_help, compatibility_note)

        # Destination + Convert card.
        out_card = self._settings_card(scroll, "3. Review and convert")
        self.aep_output_card = out_card
        out_card.pack(fill="x", padx=0, pady=(0, 8))
        dest_help = ctk.CTkLabel(
            out_card,
            text="A converted copy is created beside the original; your source "
                 "file is not overwritten.",
            font=UITheme.F(11), anchor="w", wraplength=640, justify="left",
            text_color=(getattr(self, "_palette", {}) or {}).get(
                "sub", "#95a5a6"))
        setattr(dest_help, "_theme_roles", {"text_color": "sub"})
        dest_help.pack(fill="x", padx=16, pady=(0, 8))
        self.aep_dest_lbl = ctk.CTkLabel(
            out_card, text="Choose a file first.",
            font=UITheme.F(11), anchor="w", wraplength=640, justify="left")
        self.aep_dest_lbl.pack(fill="x", padx=16, pady=(0, 8))
        self._bind_responsive_wraplength(out_card, dest_help,
                                         self.aep_dest_lbl)
        # Convert button + progress.
        self.aep_convert_btn = ctk.CTkButton(
            out_card, text="Convert file", height=UITheme.H_LG,
            state="disabled",
            command=self.start_aep_convert)
        self.aep_convert_btn.pack(fill="x", padx=16, pady=(0, 8))
        self._style_button(self.aep_convert_btn, "secondary")
        self.aep_progress = ctk.CTkProgressBar(out_card, width=400)
        self.aep_progress.pack(fill="x", padx=16, pady=(0, 12))
        self.aep_progress.set(0.0)

    def _aep_selected_paths(self):
        paths = list(getattr(self, "aep_src_paths", []) or [])
        if not paths and getattr(self, "aep_src_path", ""):
            paths = [self.aep_src_path]
        return paths

    def browse_aep_file(self):
        """Add one or more projects or presets, then inspect their versions."""
        start = getattr(self, "_prefs", {}).get("aep_last_dir", "") or ""
        if not (start and os.path.isdir(start)):
            start = os.path.expanduser("~")
        selected = filedialog.askopenfilenames(
            title="Add After Effects Projects or Presets",
            initialdir=start,
            multiple=True,
            filetypes=[("After Effects files", "*.aep *.ffx"),
                       ("After Effects Project", "*.aep"),
                       ("After Effects Preset", "*.ffx"),
                       ("All files", "*.*")])
        paths = list(selected)
        if not paths:
            return
        paths = self._merge_aep_paths(self._aep_selected_paths(), paths)
        self.aep_src_paths = paths
        self.aep_src_path = paths[0]
        self.aep_clear_files_btn.configure(state="normal")
        self.aep_src_versions = []
        self.aep_src_lbl_version = ""
        self._aep_versions_complete = False
        self._aep_selection_generation += 1
        generation = self._aep_selection_generation
        self._update_aep_target_compatibility("")
        try:
            self._set_pref(
                "aep_last_dir",
                os.path.dirname(os.path.abspath(paths[0])),
            )
        except Exception:
            pass
        if len(paths) == 1:
            selected_label = os.path.basename(paths[0])
            reading_label = "Reading file version..."
        else:
            names = [os.path.basename(path) for path in paths[:3]]
            if len(paths) > len(names):
                names.append(f"+ {len(paths) - len(names)} more")
            selected_label = f"{len(paths)} files selected: " + ", ".join(names)
            reading_label = f"Reading versions for {len(paths)} files..."
        self.aep_src_lbl.configure(text=selected_label)
        self.aep_src_ver_lbl.configure(text=reading_label)
        self.aep_progress.set(0.0)
        self._refresh_aep_dest_label()
        self._start_worker(
            lambda selected_paths=tuple(paths), gen=generation:
                self._aep_read_version_worker(selected_paths, gen),
            key=("aep-version-read", id(self)),
            replace=True,
        )

    @staticmethod
    def _merge_aep_paths(existing, added):
        """Append new files while ignoring duplicate selections."""
        paths = []
        seen = set()
        for path in (*existing, *added):
            normalized = os.path.normcase(os.path.abspath(path))
            if normalized not in seen:
                seen.add(normalized)
                paths.append(path)
        return paths

    def clear_aep_files(self):
        """Clear the selected file set and invalidate any pending version read."""
        if getattr(self, "aep_busy", False):
            return
        self._aep_selection_generation += 1
        self.aep_src_paths = []
        self.aep_src_path = ""
        self.aep_src_versions = []
        self.aep_src_lbl_version = ""
        self._aep_versions_complete = False
        self.aep_src_lbl.configure(text="No files selected")
        self.aep_src_ver_lbl.configure(
            text="The source version will be detected automatically.")
        self.aep_clear_files_btn.configure(state="disabled")
        self.aep_progress.set(0.0)
        self._update_aep_target_compatibility("")
        self._refresh_aep_dest_label()

    def _aep_read_version_worker(self, paths=None, generation=None):
        """Read selected source versions off-thread, then update the UI."""
        # local module; py_aep itself stays optional (presets never need it)
        import aep_convert  # local module
        paths = tuple(paths or self._aep_selected_paths())
        generation = (self._aep_selection_generation if generation is None
                      else generation)
        versions = []
        errors = []
        for path in paths:
            try:
                version = aep_convert.read_version(path)
            except Exception as exc:
                errors.append((
                    path, str(exc),
                    isinstance(exc, aep_convert.AepMissingDependency),
                ))
            else:
                versions.append((path, version))
        self.after(
            0,
            lambda: self._aep_versions_ready(
                paths, versions, errors, generation),
        )

    def _aep_versions_ready(self, paths, versions, errors, generation):
        """Apply version checks only if this is still the selected file set."""
        if generation != self._aep_selection_generation:
            return
        self.aep_src_versions = [
            version for _path, version in versions if version]
        self._aep_versions_complete = True
        import aep_convert
        if len(paths) == 1:
            if errors and errors[0][2]:
                self._aep_missing_dependency(errors[0][1])
                return
            if versions:
                version = versions[0][1]
                label = "Saved by %s." % aep_convert.describe_version(version)
            else:
                version = ""
                label = "Could not read this file: %s" % errors[0][1]
            self._aep_version_ready(label, version)
            return

        descriptions = sorted({
            aep_convert.describe_version(version)
            for version in self.aep_src_versions
        })
        if errors:
            label = (
                f"Read versions for {len(versions)} of {len(paths)} files; "
                f"{len(errors)} could not be read. Each conversion reports "
                "its own result."
            )
        elif descriptions:
            label = "Detected versions: " + ", ".join(descriptions)
        else:
            label = "No source versions could be detected."
        self.aep_src_lbl_version = ""
        self.aep_src_ver_lbl.configure(text=label)
        self._update_aep_target_compatibility("")
        self._refresh_aep_dest_label()
        dependency_error = next(
            (error for error in errors if error[2]), None)
        if dependency_error:
            self._aep_missing_dependency(dependency_error[1])

    def _aep_version_ready(self, label, version):
        """Show the read version, then refresh the dest line with from-to."""
        try:
            self.aep_src_lbl_version = version
            self.aep_src_versions = [version] if version else []
            self._aep_versions_complete = True
            self.aep_src_ver_lbl.configure(text=label)
        except Exception:
            pass
        self._update_aep_target_compatibility(version)
        self._refresh_aep_dest_label()

    def _update_aep_target_compatibility(self, version):
        """Disable known unsafe project targets and explain the layout change."""
        import aep_convert  # local module

        buttons = getattr(self, "aep_year_buttons", [])
        best_effort_var = getattr(self, "aep_best_effort_var", None)
        allow_unsafe = bool(best_effort_var.get()) if best_effort_var else False
        versions = getattr(self, "aep_src_versions", []) or (
            [version] if version else [])
        issues = {}
        for year, _button in buttons:
            issue = None
            for source_version in versions:
                issue = aep_convert.target_compatibility_issue(
                    source_version, year)
                if issue:
                    break
            issues[year] = issue
        for year, button in buttons:
            button.configure(
                state="disabled" if issues[year] and not allow_unsafe
                else "normal")

        available = [
            year for year, issue in issues.items()
            if not issue or allow_unsafe]
        current = self._aep_target_year()
        self._aep_target_compatible = (
            (not issues.get(current) or allow_unsafe) if issues else True)
        if available:
            if current not in available:
                current = min(available, key=lambda year: abs(year - current))
                self.aep_year_var.set(current)
            self._aep_target_compatible = not issues.get(current)
        reason = next((issue for issue in issues.values() if issue), None)
        disabled_years = [
            str(year) for year, issue in issues.items() if issue]
        if not version and versions:
            if reason:
                help_text = (
                    "Unavailable targets: %s for one or more selected files. "
                    "%s" % (", ".join(map(str, disabled_years)), reason)
                )
            else:
                help_text = (
                    "No known project-layout conflict for the selected files.")
        elif not version:
            if getattr(self, "_aep_versions_complete", False):
                help_text = (
                    "Could not check compatibility for every selected file; "
                    "each conversion validates its source.")
            else:
                help_text = (
                    "Reading source version; targets remain available until "
                    "compatibility is checked."
                    if getattr(self, "aep_src_path", "")
                    else "Choose a source file to check target compatibility.")
        elif not reason:
            help_text = "No known project-layout conflict for this source."
        elif allow_unsafe:
            help_text = (
                "Best-effort enabled for targets %s. The file may not open "
                "in the target version; the original is unchanged."
                % ", ".join(disabled_years)
            )
        elif not available:
            help_text = (
                "No listed target is compatible. Enable best-effort mode to "
                "try a version-stamp rewrite; the result may not open. %s"
                % reason
            )
        else:
            disabled = ", ".join(
                str(year) for year, issue in issues.items() if issue)
            help_text = ("Unavailable targets: %s. Enable best-effort mode "
                         "to try a version-stamp rewrite; the result may not "
                         "open. %s"
                         % (disabled, reason))
        self.aep_target_help.configure(text=help_text)

    def _on_aep_best_effort_change(self):
        version = getattr(self, "aep_src_lbl_version", "")
        self._update_aep_target_compatibility(version)
        self._refresh_aep_dest_label()

    def _aep_missing_dependency(self, message):
        """Show the py-aep install dialog; keep the version line short."""
        try:
            self.aep_src_ver_lbl.configure(
                text="Converter library missing - see the popup.")
        except Exception:
            pass
        self._show_error_dialog("Converter Library Missing", message=message)

    def _aep_target_year(self):
        try:
            return int(self.aep_year_var.get())
        except Exception:
            return 2026

    def _refresh_aep_dest_label(self):
        """Show where the converted copy will land, with the from-to route."""
        paths = self._aep_selected_paths()
        if not paths:
            self.aep_dest_lbl.configure(text="Choose a file first.")
            self.aep_convert_btn.configure(text="Convert File")
            self._set_aep_convert_available(False)
            return
        import aep_convert  # local module
        year = self._aep_target_year()
        if len(paths) > 1:
            self.aep_convert_btn.configure(text="Convert Files")
            self.aep_dest_lbl.configure(
                text=f"Convert {len(paths)} files to AE {year}; copies are "
                     "saved beside their originals.")
            self._set_aep_convert_available(
                not getattr(self, "aep_busy", False)
                and getattr(self, "_aep_target_compatible", True))
            return
        self.aep_convert_btn.configure(text="Convert File")
        try:
            dest = aep_convert.output_path_for(paths[0], year)
        except Exception:
            return
        src_ver = getattr(self, "aep_src_lbl_version", "") or ""
        self._set_aep_convert_available(
            not getattr(self, "aep_busy", False)
            and getattr(self, "_aep_target_compatible", True))
        try:
            if src_ver:
                try:
                    route = "%s \u2192 %s: " % (
                        aep_convert.describe_version(src_ver),
                        aep_convert.describe_version(
                            aep_convert.TARGET_VERSIONS[year]))
                except Exception:
                    route = ""
                self.aep_dest_lbl.configure(
                    text="%sSaves as: %s" % (route, os.path.basename(dest)))
            else:
                self.aep_dest_lbl.configure(
                    text="Saves as: %s" % os.path.basename(dest))
        except Exception:
            pass

    def _set_aep_convert_available(self, available: bool) -> None:
        self.aep_convert_btn.configure(
            state="normal" if available else "disabled")
        self._style_button(
            self.aep_convert_btn,
            "primary" if available else "secondary")

    def _on_aep_year_change(self):
        self._refresh_aep_dest_label()

    def start_aep_convert(self):
        """Validate, then convert on a worker thread (never block the UI)."""
        if getattr(self, "aep_busy", False):
            return
        paths = self._aep_selected_paths()
        if not paths:
            self.show_toast("Pick a project or preset first.", "warning")
            return
        year = self._aep_target_year()
        allow_unsafe = bool(
            getattr(self, "aep_best_effort_var", None)
            and self.aep_best_effort_var.get())
        self.aep_busy = True
        try:
            self.aep_convert_btn.configure(text="Converting...")
            self.aep_browse_btn.configure(state="disabled")
            self.aep_clear_files_btn.configure(state="disabled")
            self._set_aep_convert_available(False)
            self.aep_progress.set(0.15)
        except Exception:
            pass
        self._start_worker(
            lambda selected_paths=tuple(paths):
                self._aep_convert_worker(
                    year, selected_paths, allow_unsafe=allow_unsafe))

    def _aep_convert_worker(self, year, paths=None, allow_unsafe=False):
        """Run the relabel off-thread; all widget touches via after(0, ...)."""
        import traceback

        import aep_convert  # local module
        paths = tuple(paths or self._aep_selected_paths())
        if len(paths) > 1:
            outcomes = []
            for index, src in enumerate(paths):
                try:
                    result = aep_convert.convert(
                        src, year, allow_unsafe=allow_unsafe)
                except aep_convert.AepError as exc:
                    outcomes.append({
                        "src": src, "error": str(exc), "detail": None})
                except Exception as exc:
                    outcomes.append({
                        "src": src, "error": str(exc),
                        "detail": traceback.format_exc()})
                else:
                    outcomes.append({"src": src, "result": result})
                self.after(
                    0,
                    lambda value=(index + 1) / len(paths):
                        self.aep_progress.set(value),
                )
            self.after(
                0,
                lambda results=outcomes:
                    self._aep_batch_convert_done(results, year),
            )
            return
        src = paths[0] if paths else self.aep_src_path
        try:
            result = aep_convert.convert(
                src, year, allow_unsafe=allow_unsafe)
        except aep_convert.AepError as exc:
            message = str(exc)
            self.after(0, lambda e=message: self._aep_convert_failed(e))
            return
        except Exception as exc:
            # Unexpected failures retain a traceback for diagnosis; expected
            # conversion refusals are shown as ordinary user-facing messages.
            err, tb = str(exc), traceback.format_exc()
            self.after(0, lambda e=err, t=tb: self._aep_convert_failed(e, t))
            return
        try:
            self.aep_progress.set(0.9)
        except Exception:
            pass
        self.after(0, lambda res=result: self._aep_convert_done(res))

    def _aep_convert_done(self, result):
        """Re-enable the UI and confirm the converted copy's path."""
        self.aep_busy = False
        try:
            self.aep_browse_btn.configure(state="normal")
            self.aep_clear_files_btn.configure(
                state="normal" if self._aep_selected_paths() else "disabled")
            self.aep_convert_btn.configure(text=self._aep_convert_button_text())
            self.aep_progress.set(1.0)
        except Exception:
            pass
        self._refresh_aep_dest_label()
        import aep_convert  # local module
        try:
            back = aep_convert.describe_version(
                aep_convert.read_version(result["out_path"]))
        except Exception:
            back = "AE %d" % result["year"]
        self.show_toast("Saved %s (%s)."
                        % (os.path.basename(result["out_path"]), back),
                        "success")
        if result.get("best_effort"):
            self._show_warning_dialog(
                "Best-effort Conversion Complete",
                "A version-stamped copy was saved for AE %d. It may not open "
                "or may lose newer project data. Your original is unchanged."
                "\n\nSaved as:\n%s"
                % (result["year"], result["out_path"]))
        else:
            self._show_success_dialog(
                "Conversion Complete",
                "Your file now opens in AE %d.\nSaved as:\n%s"
                % (result["year"], result["out_path"]))

    def _aep_convert_button_text(self):
        return "Convert Files" if len(self._aep_selected_paths()) > 1 \
            else "Convert File"

    def _aep_batch_convert_done(self, outcomes, year):
        """Restore controls and show a per-file summary after batch conversion."""
        self.aep_busy = False
        successes = [item for item in outcomes if "result" in item]
        failures = [item for item in outcomes if "error" in item]
        best_effort = [
            item for item in successes
            if item["result"].get("best_effort")]
        summary = (
            f"Converted {len(successes)} of {len(outcomes)} files to AE {year}; "
            f"{len(failures)} failed."
        )
        if best_effort:
            summary += (
                f" {len(best_effort)} used best-effort version stamping and "
                "may not open in the target version.")
        details = []
        for item in outcomes:
            source = item["src"]
            if "result" in item:
                details.append(
                    f"{source}: saved as {item['result']['out_path']}"
                    + (" (best-effort; may not open)"
                       if item["result"].get("best_effort") else ""))
            else:
                details.append(f"{source}: {item['error']}")
                if item.get("detail"):
                    details.append(item["detail"])
        self.aep_dest_lbl.configure(text=summary)
        self.aep_browse_btn.configure(state="normal")
        self.aep_clear_files_btn.configure(
            state="normal" if self._aep_selected_paths() else "disabled")
        self.aep_convert_btn.configure(text=self._aep_convert_button_text())
        self.aep_progress.set(1.0)
        self._refresh_aep_dest_label()
        if failures or best_effort:
            self._show_warning_dialog(
                "Batch Conversion Finished", summary,
                detail="\n\n".join(details))
        else:
            self._show_success_dialog(
                "Batch Conversion Complete", summary,
                detail="\n\n".join(details))

    def _aep_convert_failed(self, message, detail=None):
        """Restore the UI, then show the failure with a copyable traceback."""
        self.aep_busy = False
        try:
            self.aep_browse_btn.configure(state="normal")
            self.aep_clear_files_btn.configure(
                state="normal" if self._aep_selected_paths() else "disabled")
            self.aep_convert_btn.configure(text=self._aep_convert_button_text())
            self.aep_progress.set(0.0)
        except Exception:
            pass
        self._refresh_aep_dest_label()
        self._show_error_dialog("Conversion Failed", message, detail=detail)
