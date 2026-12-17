"""MediaDrop-inspired home screen for TuneLab.

The page only owns presentation. Download, queue, search, history, preview,
and cancellation work stays in the existing page mixins and downloader layer.
"""

from __future__ import annotations

import logging
import os
import tkinter as tk
from typing import Any

import customtkinter as ctk
import downloader
from ui_theme import UITheme

logger = logging.getLogger("universal_audio_studio.pages.mediadrop")


class _URLTextBox(ctk.CTkTextbox):
    """Multiline input with the small CTkEntry API the app already uses."""

    def get(self, index1=None, index2=None):
        if index1 is None:
            return super().get("1.0", "end-1c")
        return super().get(index1, index2 or "end-1c")

    def insert(self, index, text, *args):
        if index in (0, "0", "end"):
            index = "1.0" if index in (0, "0") else "end-1c"
        return super().insert(index, text, *args)

    def delete(self, index1, index2=None):
        if index1 in (0, "0", "end"):
            index1 = "1.0" if index1 in (0, "0") else "end-1c"
        if index2 in ("end", tk.END):
            index2 = "end-1c"
        return super().delete(index1, index2)


class MediaDropHomePageMixin:
    """Build a spacious download home while retaining TuneLab's handlers."""

    tab_downloader: Any
    _palette: Any
    _prefs: Any
    _style_button: Any
    _style_option_menu: Any
    _set_dl_format: Any
    _on_dl_quality_change: Any
    _on_url_changed: Any
    _on_url_entry_focus: Any
    _on_url_enter: Any
    _clear_url_entry: Any
    _on_clear_url_clicked: Any
    _download_current: Any
    _add_current_to_queue: Any
    _cancel_active_download: Any
    _choose_save_folder: Any
    _on_audio_format_change: Any
    _on_track_search_provider_change: Any
    _start_worker: Any
    _pack_h_if_used: Any
    _history_entries: Any
    _init_queue_manager: Any
    show_frame: Any
    after: Any
    bind: Any

    def _home_card(self, parent):
        pal = self._palette
        card = ctk.CTkFrame(
            parent,
            fg_color=pal.get("surface", "#191c22"),
            corner_radius=UITheme.RADIUS_CARD,
            border_width=1,
            border_color=pal.get("hover", "#2b303a"),
        )
        setattr(card, "_theme_roles", {"fg_color": "surface", "border_color": "hover"})
        return card

    def _home_label(self, parent, text, *, size=11, bold=False, color="text", **kwargs):
        label = ctk.CTkLabel(
            parent, text=text, font=UITheme.F(size, "bold" if bold else "normal"),
            text_color=self._palette.get(color, self._palette.get("text", "#edf0f4")),
            **kwargs,
        )
        setattr(label, "_theme_roles", {"text_color": color})
        return label

    def _sync_clear_btn(self):
        """Show the clear control over the source field without reserving width."""
        try:
            self._sync_download_status()
            show = bool(self.url_entry.get().strip())
            if show == self._url_clear_btn_visible:
                return
            self._url_clear_btn_visible = show
            if show:
                self.btn_clear_url.place(relx=1.0, x=-8, y=6, anchor="ne")
            else:
                self.btn_clear_url.place_forget()
        except Exception:
            logger.debug("Could not update source clear control", exc_info=True)

    def _open_download_folder_from_home(self):
        folder = downloader.get_download_folder()
        if folder and os.path.isdir(folder):
            downloader.open_in_file_manager(folder)
        else:
            self._choose_save_folder()

    def build_downloader_view(self):
        pal = self._palette
        host = self.tab_downloader

        self.home_scroll = ctk.CTkFrame(
            host, fg_color="transparent", corner_radius=0,
        )
        self.home_scroll.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.home_scroll.grid_columnconfigure(0, weight=3, minsize=390)
        self.home_scroll.grid_columnconfigure(1, weight=2, minsize=252)

        self.dl_form_card = self._home_card(self.home_scroll)
        self.dl_form_card.grid(row=0, column=0, sticky="new", padx=(0, 14))
        self.dl_form_card.grid_columnconfigure(0, weight=1)

        self.paste_links_label = self._home_label(
            self.dl_form_card, "Paste your links", size=15, bold=True, anchor="w")
        self.paste_links_label.pack(
            fill="x", padx=16, pady=(2, 1))
        self.paste_links_hint = self._home_label(
            self.dl_form_card, "Paste one or more links.",
            size=10, color="sub", anchor="w",
        )
        self.paste_links_hint.pack(fill="x", padx=16, pady=(0, 6))

        input_wrap = ctk.CTkFrame(
            self.dl_form_card, fg_color=pal.get("bg", "#111318"),
            corner_radius=UITheme.RADIUS_FIELD, border_width=1,
            border_color=pal.get("hover", "#2b303a"),
        )
        setattr(input_wrap, "_theme_roles", {"fg_color": "bg", "border_color": "hover"})
        input_wrap.pack(fill="x", padx=16, pady=(0, UITheme.RHYTHM // 2))
        self._dl_input_frame = input_wrap
        input_wrap.grid_columnconfigure(0, weight=1)
        self.url_entry = _URLTextBox(
            input_wrap, height=UITheme.H_SOURCE, corner_radius=UITheme.RADIUS_FIELD,
            border_width=0, fg_color="transparent", wrap="word",
            font=UITheme.F(11), text_color=pal.get("text", "#edf0f4"),
            scrollbar_button_color=pal.get("hover", "#2b303a"),
        )
        self.url_entry.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=2)
        setattr(self.url_entry, "_theme_roles", {"fg_color": "bg", "text_color": "text"})
        self.url_entry.bind("<FocusIn>", lambda _event: self._on_url_entry_focus(True))
        self.url_entry.bind("<FocusOut>", lambda _event: self._on_url_entry_focus(False))
        self.btn_clear_url = ctk.CTkButton(
            input_wrap, text="×", width=26, height=UITheme.H_XS,
            fg_color="transparent", hover_color=pal.get("hover", "#2b303a"),
            text_color=pal.get("sub", "#8790a0"), corner_radius=13,
            command=self._on_clear_url_clicked,
        )
        setattr(self.btn_clear_url, "_theme_roles", {
            "hover_color": "hover", "text_color": "sub"})
        self.btn_clear_url.place(relx=1.0, x=-8, y=6, anchor="ne")
        self.btn_clear_url.place_forget()
        self._url_clear_btn_visible = False
        self._home_label(
            self.dl_form_card, "Paste links one per line. Only save media you have permission to use.",
            size=9, color="sub", anchor="w",
        ).pack(fill="x", padx=16, pady=(0, UITheme.RHYTHM))

        # Let people enter a source first, then choose format and destination.
        options_label = self._home_label(
            self.dl_form_card, "DOWNLOAD OPTIONS", size=9, color="sub", anchor="w")
        self.download_options_label = options_label
        options_label.pack(fill="x", padx=16, pady=(12, 5))
        options_row = ctk.CTkFrame(self.dl_form_card, fg_color="transparent")
        self.download_options_row = options_row
        options_row.pack(fill="x", padx=16, pady=(0, UITheme.RHYTHM))
        self._dl_format = tk.StringVar(value="audio")
        toggle = ctk.CTkFrame(
            options_row, fg_color=pal.get("bg", "#111318"),
            corner_radius=UITheme.RADIUS_MD, border_width=1,
            border_color=pal.get("hover", "#2b303a"),
        )
        setattr(toggle, "_theme_roles", {"fg_color": "bg", "border_color": "hover"})
        toggle.pack(anchor="center")
        toggle.grid_columnconfigure(0, weight=1)
        toggle.grid_columnconfigure(1, weight=1)
        self.btn_fmt_audio = ctk.CTkButton(
            toggle, text="Audio", width=112, height=UITheme.H_FIELD,
            font=UITheme.F(10), corner_radius=UITheme.RADIUS_SM,
            command=lambda: self._set_dl_format("audio"),
        )
        self.btn_fmt_audio.grid(row=0, column=0, sticky="ew", padx=3, pady=3)
        self.btn_fmt_video = ctk.CTkButton(
            toggle, text="Video", width=112, height=UITheme.H_FIELD,
            font=UITheme.F(10), corner_radius=UITheme.RADIUS_SM,
            command=lambda: self._set_dl_format("video"),
        )
        self.btn_fmt_video.grid(row=0, column=1, sticky="ew", padx=3, pady=3)

        quality = ctk.CTkFrame(options_row, fg_color="transparent")
        quality.pack(fill="x", pady=(6, 0))
        quality_controls = ctk.CTkFrame(quality, fg_color="transparent")
        quality_controls.pack(anchor="center")
        self.quality_lbl = self._home_label(
            quality_controls, "Audio quality", size=10, color="sub", anchor="w")
        self.quality_lbl.pack(side="left", padx=(0, 8))
        self.fmt_option = ctk.CTkOptionMenu(
            quality_controls, width=184, height=UITheme.H_FIELD,
            font=UITheme.F(10),
            values=[p["label"] for p in downloader.AUDIO_FORMATS.values()],
            command=self._on_dl_quality_change,
        )
        self.fmt_option.set(downloader.AUDIO_FORMATS.get(
            downloader.get_audio_format(), {"label": "MP3 (VBR High)"})["label"])
        self.fmt_option.pack(side="right")
        self._style_option_menu(self.fmt_option)

        self.save_folder_row = ctk.CTkFrame(self.dl_form_card, fg_color="transparent")
        self.save_folder_row.pack(fill="x", padx=16, pady=(0, UITheme.RHYTHM))
        self.save_folder_row.grid_columnconfigure(0, weight=1)
        self.save_folder_lbl = ctk.CTkButton(
            self.save_folder_row, text="", height=UITheme.H_FIELD, anchor="w",
            font=UITheme.F(10),
            command=self._choose_save_folder,
        )
        self.save_folder_lbl.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._style_button(self.save_folder_lbl, "ghost", bordered=True, icon="folder")
        self.btn_open_download_folder = ctk.CTkButton(
            self.save_folder_row, text="Open", width=76, height=UITheme.H_FIELD,
            font=UITheme.F(10),
            command=self._open_download_folder_from_home,
        )
        self.btn_open_download_folder.grid(row=0, column=1, sticky="e")
        self._style_button(self.btn_open_download_folder, "ghost", bordered=True)
        self._update_save_folder_label()

        action_row = ctk.CTkFrame(self.dl_form_card, fg_color="transparent")
        action_row.pack(fill="x", padx=16, pady=(0, UITheme.RHYTHM))
        action_row.grid_columnconfigure(0, weight=1)
        action_row.grid_columnconfigure(1, weight=1)
        self.btn_download = ctk.CTkButton(
            action_row, text="Start download", height=UITheme.H_LG,
            font=UITheme.F(10, "bold"),
            command=self._download_current,
        )
        self.btn_download.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self._style_button(self.btn_download, "primary", icon="download")
        self.btn_add_to_queue = ctk.CTkButton(
            action_row, text="Add to queue", height=UITheme.H_LG,
            font=UITheme.F(10, "bold"),
            command=self._add_current_to_queue,
        )
        self.btn_add_to_queue.grid(row=0, column=1, sticky="ew")
        self._style_button(self.btn_add_to_queue, "ghost", bordered=True, icon="plus")

        # Preview controls remain reachable from the page without crowding the
        # download action. The native preview surface is retained below cards.
        self.preview_frame = ctk.CTkFrame(self.dl_form_card, fg_color="transparent")
        self.preview_frame.pack(fill="x", padx=16, pady=(0, UITheme.RHYTHM))
        self.preview_controls = ctk.CTkFrame(self.preview_frame, fg_color="transparent")
        self.preview_controls.pack(anchor="center")
        self.btn_preview_audio = ctk.CTkButton(
            self.preview_controls, text="Preview audio", width=112, height=UITheme.H_SM,
            font=UITheme.F(10),
            command=lambda: self._start_worker(self.preview_audio),
        )
        self.btn_preview_audio.grid(row=0, column=0, padx=4)
        self._style_button(self.btn_preview_audio, "secondary", icon="play")
        self.btn_stop_audio = ctk.CTkButton(
            self.preview_controls, text="Stop audio", width=90, height=UITheme.H_SM,
            font=UITheme.F(10),
            command=self.stop_preview_audio, state="disabled",
        )
        self.btn_stop_audio.grid(row=0, column=1, padx=4)
        self._style_button(self.btn_stop_audio, "danger", icon="stop")
        self.btn_stop_audio.grid_remove()
        self.btn_preview_video = ctk.CTkButton(
            self.preview_controls, text="Preview video", width=112, height=UITheme.H_SM,
            font=UITheme.F(10),
            command=lambda: self._start_worker(self.preview_video),
        )
        self.btn_preview_video.grid(row=0, column=2, padx=4)
        self._style_button(self.btn_preview_video, "secondary", icon="play")
        self.btn_stop_video = ctk.CTkButton(
            self.preview_controls, text="Stop video", width=90, height=UITheme.H_SM,
            font=UITheme.F(10),
            command=self.stop_preview_video, state="disabled",
        )
        self.btn_stop_video.grid(row=0, column=3, padx=4)
        self._style_button(self.btn_stop_video, "danger", icon="stop")
        self.btn_stop_video.grid_remove()
        # The old callbacks pack these direct children into this card when a
        # transfer starts and restore discovery when it ends.
        self._status_pill = ctk.CTkFrame(
            self.dl_form_card, fg_color=pal.get("sidebar_active", "#283326"),
            corner_radius=14,
        )
        setattr(self._status_pill, "_theme_roles", {"fg_color": "sidebar_active"})
        self._status_dot = self._home_label(self._status_pill, "●", size=9, color="success")
        self._status_dot.pack(side="left", padx=(12, 6), pady=6)
        self.dl_status = self._home_label(self._status_pill, "Ready for your next link", size=9)
        self.dl_status.pack(side="left", padx=(0, 12), pady=6)
        self._status_pill.pack(fill="x", padx=20, pady=(0, UITheme.RHYTHM))
        self._status_pill.pack_forget()

        self._progress_row = ctk.CTkFrame(
            self.dl_form_card, fg_color=pal.get("bg", "#111318"),
            corner_radius=UITheme.RADIUS_MD, border_width=1,
            border_color=pal.get("hover", "#2b303a"),
        )
        setattr(self._progress_row, "_theme_roles", {"fg_color": "bg", "border_color": "hover"})
        status_line = ctk.CTkFrame(self._progress_row, fg_color="transparent")
        status_line.pack(fill="x", padx=12, pady=(9, 4))
        self.dl_progress_status = self._home_label(status_line, "Downloading…", size=10, bold=True, anchor="w")
        self.dl_progress_status.pack(side="left")
        self.dl_progress_text = self._home_label(status_line, "", size=9, color="sub", anchor="e")
        self.dl_progress_text.pack(side="right")
        progress_line = ctk.CTkFrame(self._progress_row, fg_color="transparent")
        progress_line.pack(fill="x", padx=12, pady=(0, 9))
        self.progress_bar = ctk.CTkProgressBar(
            progress_line, height=UITheme.H_PROGRESS)
        self.progress_bar.set(0)
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.btn_cancel_download = ctk.CTkButton(
            progress_line, text="Cancel", width=78, height=UITheme.H_CTRL,
            command=self._cancel_active_download, state="disabled",
        )
        self.btn_cancel_download.pack(side="right")
        self._style_button(self.btn_cancel_download, "danger", icon="close")
        self._progress_row.pack(fill="x", padx=20, pady=(0, UITheme.RHYTHM))
        self._progress_row.pack_forget()

        self.dl_detail = self._home_label(self.dl_form_card, "", size=9, color="sub", anchor="w")
        self._pack_h_if_used(
            self.dl_detail, fill="x", padx=20,
            pady=(0, UITheme.PAD_Y_SMALL))
        self.dl_speed_lbl = self._home_label(self.dl_form_card, "", size=9, color="sub", anchor="w")
        self._pack_h_if_used(self.dl_speed_lbl, fill="x", padx=20, pady=(0, UITheme.RHYTHM))

        # The right rail contains the supporting tools in one compact column.
        side = ctk.CTkFrame(self.home_scroll, fg_color="transparent")
        self.side_frame = side
        side.grid(row=0, column=1, sticky="new")

        # Search/discovery remains available on the same page, below the queue.
        discover = self._home_card(side)
        self._dl_discover_card = discover
        self.dl_context_frame = ctk.CTkFrame(discover, fg_color="transparent")
        self.dl_context_frame.pack(fill="x", padx=12, pady=10)
        discover_header = ctk.CTkFrame(self.dl_context_frame, fg_color="transparent")
        discover_header.pack(fill="x", pady=(0, UITheme.PAD_Y_SMALL))
        self.dl_context_title = self._home_label(discover_header, "Discover music", size=13, bold=True, anchor="w")
        self.dl_context_title.pack(anchor="w")
        self.track_search_provider_var = tk.StringVar(value="YouTube")
        self.track_search_provider = ctk.CTkSegmentedButton(
            discover_header, values=["YouTube", "SoundCloud"],
            variable=self.track_search_provider_var,
            command=self._on_track_search_provider_change, height=UITheme.H_SM,
            font=UITheme.F(9),
        )
        setattr(self.track_search_provider, "_theme_roles", {
            "selected_color": "accent",
            "selected_hover_color": "accent_hover",
            "unselected_color": "sidebar_active",
            "unselected_hover_color": "hover",
            "text_color": "text",
            "fg_color": "surface",
        })
        self.track_search_provider.pack(anchor="e", pady=(4, 0))
        self.dl_context_hint = self._home_label(
            self.dl_context_frame,
            "Search by title, artist, or mood; choose a result to load its link.",
            size=9, color="sub", anchor="w", justify="left",
        )
        self.dl_context_hint.pack(fill="x", pady=(0, UITheme.RHYTHM))
        self.dl_discovery_empty = ctk.CTkFrame(
            self.dl_context_frame, fg_color="transparent", corner_radius=0,
            width=1, height=1,
        )
        # Keep the callback target without reserving a blank 200px frame.
        self.dl_search_results = ctk.CTkScrollableFrame(
            self.dl_context_frame, height=52, corner_radius=0,
            fg_color="transparent", border_width=0,
            scrollbar_button_color=pal.get("hover", "#2b303a"),
        )
        setattr(self.dl_search_results, "_theme_roles", {
            "scrollbar_button_color": "hover"})
        self.dl_search_results._parent_frame.configure(height=52)
        self.dl_search_results._parent_frame.grid_propagate(False)
        self._hide_download_search_results()
        self._track_search_generation = 0
        self._track_search_after = None

        # Keep queue controls beside link entry so batch downloads do not
        # require a separate navigation page.
        self.queue_preview_card = self._home_card(side)
        self.queue_preview_card.pack(fill="x")
        discover.pack(fill="x", pady=(UITheme.RHYTHM, 0))
        queue_head = ctk.CTkFrame(self.queue_preview_card, fg_color="transparent")
        queue_head.pack(fill="x", padx=14, pady=(8, 4))
        queue_title = ctk.CTkFrame(queue_head, fg_color="transparent")
        queue_title.pack(fill="x")
        self._home_label(queue_title, "Queue", size=13, bold=True).pack(side="left")
        self.queue_preview_count = self._home_label(
            queue_title, "0", size=9, bold=True, color="accent",
        )
        self.queue_preview_count.pack(side="left", padx=(8, 0))
        self.queue_preview_actions = ctk.CTkFrame(queue_head, fg_color="transparent")
        self.queue_preview_actions.pack(anchor="center", pady=(4, 0))
        self.btn_home_queue_start = ctk.CTkButton(
            self.queue_preview_actions, text="Start", width=76,
            height=UITheme.H_SM, font=UITheme.F(10),
            command=self._queue_start,
        )
        self.btn_home_queue_start.pack(side="left", padx=4)
        self._style_button(self.btn_home_queue_start, "primary", icon="play")
        self.btn_home_queue_cancel = ctk.CTkButton(
            self.queue_preview_actions, text="Cancel", width=76,
            height=UITheme.H_SM, font=UITheme.F(10),
            command=self._queue_cancel_all, state="disabled",
        )
        self.btn_home_queue_cancel.pack(side="left", padx=4)
        self._style_button(self.btn_home_queue_cancel, "danger", icon="close")
        self.btn_home_queue_clear = ctk.CTkButton(
            self.queue_preview_actions, text="Clear", width=76,
            height=UITheme.H_SM, font=UITheme.F(10),
            command=self._queue_clear_completed, state="disabled",
        )
        self.btn_home_queue_clear.pack(side="left", padx=4)
        self._style_button(self.btn_home_queue_clear, "ghost", bordered=True)
        self.queue_preview_rows = ctk.CTkFrame(self.queue_preview_card, fg_color="transparent")
        self.queue_preview_rows.pack(fill="x", padx=14, pady=(0, 6))
        self._home_label(
            self.queue_preview_rows, "Nothing queued yet", size=10, bold=True,
        ).pack(pady=(8, 2))
        self._home_label(
            self.queue_preview_rows, "Your downloads will show up here.",
            size=9, color="sub",
        ).pack(pady=(0, UITheme.RHYTHM))

        # Recent downloads sit with the queue and discovery. Selecting one
        # loads its source URL into the link field for another download.
        self.recent_card = self._home_card(side)
        self.recent_card.pack(fill="x", pady=(UITheme.RHYTHM, 0))
        recent_head = ctk.CTkFrame(self.recent_card, fg_color="transparent")
        recent_head.pack(fill="x", padx=8, pady=(4, 2))
        recent_title = ctk.CTkFrame(recent_head, fg_color="transparent")
        recent_title.pack(fill="x")
        self._home_label(recent_title, "Recently downloaded", size=13, bold=True).pack(side="left")
        self.recent_count = self._home_label(recent_title, "0", size=9, color="sub")
        self.recent_count.pack(side="left", padx=(7, 0))
        self.recent_rows = ctk.CTkScrollableFrame(
            self.recent_card, height=60, corner_radius=UITheme.RADIUS_SM,
            fg_color="transparent", border_width=0,
            scrollbar_button_color=self._palette.get("hover", "#2b303a"),
        )
        setattr(self.recent_rows, "_theme_roles", {
            "scrollbar_button_color": "hover"})
        self.recent_rows.pack(fill="x", padx=4, pady=(0, UITheme.RHYTHM // 2))
        self._home_label(
            self.recent_rows, "Your finished downloads will appear here.",
            size=9, color="sub", anchor="w",
        ).pack(fill="x", padx=10, pady=10)
        self.preview_panel = tk.Frame(host, bg="black", width=280, height=170)
        self.preview_panel.pack_forget()

        self._ytdlp_notice_lbl = self._home_label(
            self.dl_form_card, "", size=9, bold=True, color="warning",
            wraplength=440, justify="center",
        )
        self._pack_h_if_used(self._ytdlp_notice_lbl, fill="x", padx=20, pady=(0, UITheme.RHYTHM))

        self.url_entry.bind("<Return>", lambda _event: None)
        self.url_entry.bind("<Control-Return>", self._on_url_enter)
        self.url_entry.bind("<KP_Enter>", lambda event: None)
        self.url_entry.bind("<Escape>", self._clear_url_entry)
        self.url_entry.bind("<KeyRelease>", lambda _event: self._on_url_changed())
        self.url_entry.bind("<<Paste>>", lambda _event: self.after(1, self._on_url_changed))
        self.tab_downloader.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._home_single_column = None
        self.home_scroll.bind("<Configure>", self._layout_home_columns, add="+")
        self.after_idle(self._layout_home_columns)

        self._set_dl_format(self._dl_format.get())
        self._init_queue_manager()
        self._refresh_download_queue_preview()
        self._refresh_home_recent()

    def _hide_download_search_results(self):
        """Hide every CTkScrollableFrame manager, including its inner canvas."""
        frame = getattr(self, "dl_search_results", None)
        if frame is None:
            return
        try:
            frame.pack_forget()
        except Exception:
            pass
        for attr in ("_parent_frame", "_parent_canvas"):
            widget = getattr(frame, attr, None)
            if widget is None:
                continue
            try:
                if widget.winfo_manager() == "pack":
                    widget.pack_forget()
                else:
                    widget.grid_remove()
            except Exception:
                pass

    def _show_download_search_results(self):
        """Restore the scroll frame only when it has visible search matches."""
        frame = getattr(self, "dl_search_results", None)
        if frame is None:
            return
        try:
            parent = getattr(frame, "_parent_frame", None)
            canvas = getattr(frame, "_parent_canvas", None)
            if parent is not None:
                parent.pack(fill="x")
            if canvas is not None:
                canvas.grid()
            frame.pack(fill="x")
        except Exception:
            logger.debug("Could not show download search results",
                         exc_info=True)

    def _layout_home_columns(self, _event=None):
        """Keep the download card and right rail inside the live viewport."""
        try:
            width = int(self.home_scroll.winfo_width())
            if width < 2:
                return
            single_column = width < 670
            if single_column == self._home_single_column:
                return
            self._home_single_column = single_column
            if single_column:
                self.home_scroll.grid_columnconfigure(0, weight=1, minsize=0)
                self.home_scroll.grid_columnconfigure(1, weight=0, minsize=0)
                self.dl_form_card.grid_configure(
                    row=0, column=0, columnspan=1, padx=0)
                self.side_frame.grid_configure(
                    row=1, column=0, columnspan=1, sticky="ew", padx=0,
                    pady=(UITheme.RHYTHM, 0))
            else:
                self.home_scroll.grid_columnconfigure(0, weight=3, minsize=390)
                self.home_scroll.grid_columnconfigure(1, weight=2, minsize=252)
                self.dl_form_card.grid_configure(
                    row=0, column=0, columnspan=1, padx=(0, 12))
                self.side_frame.grid_configure(
                    row=0, column=1, columnspan=1, sticky="new", padx=0,
                    pady=0)
        except Exception:
            logger.debug("Could not adapt the download layout", exc_info=True)

    def _refresh_download_queue_preview(self):
        if not getattr(self, "queue_preview_rows", None):
            return
        try:
            manager = getattr(self, "_queue_manager", None)
            items = list(getattr(manager, "items", []) or [])
            running = bool(manager and getattr(manager, "is_running", False))
            direct_active = False
            try:
                direct_active = str(self.btn_download.cget("state")) == "disabled"
            except Exception:
                pass
            pending = sum(1 for item in items if item.status in ("pending", "active"))
            pending += int(direct_active)
            pending_text = str(pending)
            if self.queue_preview_count.cget("text") != pending_text:
                self.queue_preview_count.configure(text=pending_text)
            if hasattr(self, "btn_home_queue_start"):
                states = (
                    (self.btn_home_queue_start,
                     "normal" if any(item.status == "pending" for item in items)
                     and not running else "disabled"),
                    (self.btn_home_queue_cancel,
                     "normal" if running else "disabled"),
                    (self.btn_home_queue_clear,
                     "normal" if any(item.status in ("done", "failed", "skipped")
                                     for item in items) else "disabled"),
                )
                for button, state in states:
                    if button.cget("state") != state:
                        button.configure(state=state)
            signature = (
                bool(direct_active),
                tuple((id(item), getattr(item, "status", "pending"),
                       getattr(item, "title", ""), getattr(item, "url", ""))
                      for item in items[:2]),
                len(items),
            )
            if signature == getattr(self, "_queue_preview_signature", None):
                return
            self._queue_preview_signature = signature
            for child in self.queue_preview_rows.winfo_children():
                child.destroy()
            if not items and direct_active:
                row = ctk.CTkFrame(
                    self.queue_preview_rows, fg_color=self._palette.get("bg", "#111318"),
                    corner_radius=UITheme.RADIUS_MD,
                )
                setattr(row, "_theme_roles", {"fg_color": "bg"})
                row.pack(fill="x", pady=(24, 12))
                self._home_label(row, "●", size=8, color="accent").pack(side="left", padx=(10, 7), pady=12)
                self._home_label(row, "Downloading media", size=9, anchor="w").pack(
                    side="left", fill="x", expand=True, pady=10)
                self._home_label(row, "ACTIVE", size=7, color="sub").pack(side="right", padx=10)
                return
            if not items:
                self._home_label(
                    self.queue_preview_rows, "Nothing queued yet", size=10,
                    bold=True,
                ).pack(pady=(8, 2))
                self._home_label(
                    self.queue_preview_rows, "Your downloads will show up here.",
                    size=9, color="sub",
                ).pack(pady=(0, UITheme.RHYTHM))
                return
            for index, item in enumerate(items[:2]):
                row = ctk.CTkFrame(
                    self.queue_preview_rows, fg_color=self._palette.get("bg", "#111318"),
                    corner_radius=UITheme.RADIUS_MD,
                )
                setattr(row, "_theme_roles", {"fg_color": "bg"})
                row.pack(fill="x", pady=3)
                status = str(getattr(item, "status", "pending")).upper()
                icon_color = "success" if status == "DONE" else "accent" if status in ("PENDING", "ACTIVE") else "warning"
                self._home_label(row, "●", size=9, color=icon_color).pack(side="left", padx=(10, 7), pady=10)
                title = str(getattr(item, "title", "") or getattr(item, "url", "Download"))
                if len(title) > 30:
                    title = title[:29] + "…"
                self._home_label(
                    row, title, size=9, anchor="w", justify="left", wraplength=210,
                ).pack(side="left", fill="x", expand=True, padx=(0, 6), pady=8)
                self._home_label(row, status, size=9, color="sub").pack(side="right", padx=(0, 4))
                remove = ctk.CTkButton(
                    row, text="×", width=24, height=UITheme.H_XS,
                    command=lambda i=index: self._remove_home_queue_item(i),
                )
                remove.pack(side="right", padx=(0, 6), pady=4)
                self._style_button(remove, "ghost")
            if len(items) > 2:
                self._home_label(
                    self.queue_preview_rows, f"and {len(items) - 2} more", size=9, color="sub",
                ).pack(anchor="e", padx=4, pady=(2, 0))
        except Exception:
            logger.debug("Queue preview refresh failed", exc_info=True)

    def _remove_home_queue_item(self, index):
        manager = getattr(self, "_queue_manager", None)
        if manager is not None and manager.remove_at(index):
            self._refresh_queue_tab()
        else:
            self._refresh_download_queue_preview()

    def _refresh_home_recent(self, _entries=None, force=False):
        if not getattr(self, "recent_rows", None):
            return
        if _entries is not None:
            entries = [entry for entry in _entries if isinstance(entry, dict)]
            entries.sort(
                key=lambda entry: float(
                    entry.get("completed_at")
                    or entry.get("timestamp")
                    or 0),
                reverse=True,
            )
            self._home_recent_entries_cache = entries
            self._render_home_recent(entries)
            return
        if force:
            self._home_recent_entries_cache = None
        entries_cache = getattr(self, "_home_recent_entries_cache", None)
        if entries_cache is not None:
            self._render_home_recent(entries_cache)
            return
        if getattr(self, "_home_recent_read_pending", False):
            self._home_recent_read_again = True
            return
        self._home_recent_read_pending = True
        self._home_recent_read_again = False

        def _read():
            try:
                rows = self._history_entries() or []
                entries = [entry for entry in rows if isinstance(entry, dict)]

                def _completed(entry):
                    try:
                        return float(entry.get("completed_at")
                                     or entry.get("timestamp") or 0)
                    except (TypeError, ValueError):
                        return 0.0

                entries.sort(key=_completed, reverse=True)
            except Exception:
                logger.debug("Recent download history read failed", exc_info=True)
                entries = []

            def _apply():
                self._home_recent_read_pending = False
                self._home_recent_entries_cache = entries
                self._render_home_recent(entries)
                if getattr(self, "_home_recent_read_again", False):
                    self._home_recent_read_again = False
                    self._refresh_home_recent()

            try:
                self.after(0, _apply)
            except Exception:
                self._home_recent_read_pending = False

        try:
            self._start_worker(_read, key=("home-recent", id(self)), replace=True)
        except Exception:
            self._home_recent_read_pending = False
            logger.debug("Could not start recent download refresh", exc_info=True)

    def _render_home_recent(self, entries):
        """Render at most seven cached recent entries on the Tk thread."""
        try:
            recent_count = str(len(entries))
            if self.recent_count.cget("text") != recent_count:
                self.recent_count.configure(text=recent_count)
            # Keep typical history visible while containing long lists here.
            visible_rows = max(1, min(len(entries), 3))
            rows_height = 42 if not entries else visible_rows * 58
            if int(self.recent_rows.cget("height")) != rows_height:
                self.recent_rows.configure(height=rows_height)
            # CTkScrollableFrame's scrollbar otherwise keeps its default
            # 200px requested height even when the list viewport is shorter.
            if int(self.recent_rows._parent_frame.cget("height")) != rows_height:
                self.recent_rows._parent_frame.configure(height=rows_height)
            if not getattr(self, "_recent_scroll_fixed", False):
                self.recent_rows._parent_frame.grid_propagate(False)
                self._recent_scroll_fixed = True
            signature = tuple(
                (entry.get("url"), entry.get("title"), entry.get("filepath"),
                 entry.get("status"), entry.get("completed_at"),
                 bool(entry.get("is_video")))
                for entry in entries[:7]
            )
            if signature == getattr(self, "_home_recent_signature", None):
                return
            self._home_recent_signature = signature
            for child in self.recent_rows.winfo_children():
                child.destroy()
            if not entries:
                self._home_label(
                    self.recent_rows, "Your finished downloads will appear here.",
                    size=10, color="sub", anchor="w",
                ).pack(fill="x", padx=10, pady=8)
                return
            for entry in entries[:7]:
                name = str(entry.get("title") or os.path.basename(str(entry.get("filepath") or "")) or "Untitled download")
                detail = "Video" if entry.get("is_video") else "Audio"
                row = ctk.CTkFrame(
                    self.recent_rows, fg_color="transparent", corner_radius=UITheme.RADIUS_SM,
                )
                row._recent_entry = dict(entry)
                row.pack(fill="x", padx=4, pady=2)
                glyph = "▶" if entry.get("is_video") else "♫"
                glyph_label = self._home_label(row, glyph, size=11, color="accent")
                glyph_label.pack(
                    side="left", padx=(8, 8), pady=(5, 0), anchor="n")
                text_group = ctk.CTkFrame(row, fg_color="transparent")
                text_group.pack(side="left", fill="x", expand=True, pady=(4, 5))
                title = self._home_label(
                    text_group, name, size=11, bold=True,
                    anchor="w", justify="left", wraplength=180,
                )
                title.pack(fill="x", anchor="w")
                self._bind_responsive_wraplength(
                    text_group, title, maximum=220, minimum=90,
                    horizontal_inset=4,
                )
                meta = self._home_label(
                    text_group, f"{detail}  ·  Click to reuse link",
                    size=9, color="sub", anchor="w",
                )
                meta.pack(fill="x", anchor="w", pady=(1, 0))
                use_btn = ctk.CTkButton(
                    row, text="↗", width=26, height=UITheme.H_XS,
                    font=UITheme.F(10),
                    command=lambda e=dict(entry): self._open_home_recent_entry(e),
                )
                use_btn.pack(side="right", padx=(2, 8), pady=6)
                self._style_button(use_btn, "ghost")
                open_entry = lambda _event, e=dict(entry): self._open_home_recent_entry(e)
                for widget in (row, glyph_label, title, meta):
                    widget.bind("<Button-1>", open_entry, add="+")
        except Exception:
            logger.debug("Recent download refresh failed", exc_info=True)

    def _open_home_recent_entry(self, entry):
        url = str(entry.get("url") or "").strip()
        if not url:
            self.show_toast("This download has no saved source link.", "info")
            return
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, url)
        self._on_url_changed()
        self.url_entry.focus_set()
