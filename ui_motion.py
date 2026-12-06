"""Motion helpers (Phase 5) - small, Tk-safe animation utilities."""
import math
import tkinter as tk


def fade_in(widget, steps=8, delay=16):
    """Fade a widget in by animating its alpha-ish opacity via after()."""
    try:
        widget.attributes("-alpha", 0.0)
    except Exception:
        return
    def _step(i):
        try:
            widget.attributes("-alpha", min(1.0, i / steps))
        except Exception:
            return
        if i < steps:
            widget.after(delay, lambda: _step(i + 1))
    _step(1)


def slide_in(widget, distance: float = 12, steps: int = 8,
             delay: int = 16) -> None:
    """Slide a placed widget in from the left without changing its layout.

    Widgets managed by pack/grid are left untouched. Repeated calls on the
    same widget cancel older runs and retain the original destination.
    """
    if steps < 1:
        raise ValueError("steps must be at least 1")
    if delay < 0:
        raise ValueError("delay cannot be negative")
    try:
        distance = float(distance)
    except (TypeError, ValueError) as exc:
        raise ValueError("distance must be a finite number") from exc
    if not math.isfinite(distance):
        raise ValueError("distance must be a finite number")

    try:
        if widget.winfo_manager() != "place":
            return
        current_x = float(widget.place_info().get("x", 0))
    except (AttributeError, TypeError, ValueError, tk.TclError):
        return

    active = bool(getattr(widget, "_slide_in_active", False))
    target_x = (float(getattr(widget, "_slide_in_target_x", current_x))
                if active else current_x)
    token = int(getattr(widget, "_slide_in_token", 0)) + 1
    widget._slide_in_token = token
    widget._slide_in_active = True
    widget._slide_in_target_x = target_x
    start_x = target_x - distance

    try:
        widget.place_configure(x=round(start_x))
    except tk.TclError:
        widget._slide_in_active = False
        return

    def _step(index: int) -> None:
        if getattr(widget, "_slide_in_token", None) != token:
            return
        t = index / steps
        eased = 1 - (1 - t) ** 3
        x = round(start_x + (target_x - start_x) * eased)
        try:
            widget.place_configure(x=x)
        except tk.TclError:
            widget._slide_in_active = False
            return
        if index < steps:
            try:
                widget.after(delay, lambda: _step(index + 1))
            except tk.TclError:
                widget._slide_in_active = False
        else:
            widget._slide_in_active = False

    try:
        widget.after(delay, lambda: _step(1))
    except tk.TclError:
        widget._slide_in_active = False
