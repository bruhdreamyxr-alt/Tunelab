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


def slide_over(widget, steps=12, delay=12, on_complete=None) -> bool:
    """Slide a placed widget over its sibling from the parent's right edge."""
    if steps < 1:
        raise ValueError("steps must be at least 1")
    if delay < 0:
        raise ValueError("delay cannot be negative")

    try:
        if widget.winfo_manager() != "place":
            return False
        parent = widget.master
        width = float(parent.winfo_width())
        current_x = float(widget.place_info().get("x", 0))
    except (AttributeError, TypeError, ValueError, tk.TclError):
        return False
    if width <= 1:
        return False

    if getattr(widget, "_slide_over_active", False):
        current_x = float(getattr(widget, "_slide_over_target_x", current_x))
    token = int(getattr(widget, "_slide_over_token", 0)) + 1
    widget._slide_over_token = token
    widget._slide_over_active = True
    widget._slide_over_target_x = current_x

    pending = getattr(widget, "_slide_over_after_id", None)
    if pending is not None:
        try:
            widget.after_cancel(pending)
        except (AttributeError, tk.TclError):
            pass

    try:
        widget.place_configure(x=round(current_x + width))
    except tk.TclError:
        widget._slide_over_active = False
        return False

    def _finish() -> None:
        try:
            widget.place_configure(x=round(current_x))
        except tk.TclError:
            pass
        widget._slide_over_active = False
        widget._slide_over_after_id = None
        if on_complete is not None:
            on_complete()

    def _step(index: int) -> None:
        if getattr(widget, "_slide_over_token", None) != token:
            return
        t = min(1.0, index / steps)
        eased = 1 - (1 - t) ** 3
        try:
            live_width = float(parent.winfo_width())
            if live_width <= 1:
                live_width = width
            x = round(current_x + live_width * (1 - eased))
            widget.place_configure(x=x)
        except (AttributeError, TypeError, ValueError, tk.TclError):
            _finish()
            return

        if index < steps:
            try:
                widget._slide_over_after_id = widget.after(
                    delay, lambda: _step(index + 1))
            except tk.TclError:
                _finish()
            return

        _finish()

    try:
        widget._slide_over_after_id = widget.after(delay, lambda: _step(1))
    except tk.TclError:
        try:
            widget.place_configure(x=round(current_x))
        except tk.TclError:
            pass
        widget._slide_over_active = False
        widget._slide_over_after_id = None
        return False
    return True


def finish_slide_over(widget) -> None:
    """Cancel an in-flight slide-over and leave its widget at the final x."""
    token = int(getattr(widget, "_slide_over_token", 0)) + 1
    widget._slide_over_token = token
    pending = getattr(widget, "_slide_over_after_id", None)
    if pending is not None:
        try:
            widget.after_cancel(pending)
        except (AttributeError, tk.TclError):
            pass
    try:
        widget.place_configure(
            x=round(float(getattr(widget, "_slide_over_target_x", 0))))
    except (AttributeError, TypeError, ValueError, tk.TclError):
        pass
    widget._slide_over_active = False
    widget._slide_over_after_id = None
