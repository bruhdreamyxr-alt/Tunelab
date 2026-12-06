import unittest

from ui_motion import slide_in


class FakePlacedWidget:
    def __init__(self, x=0, manager="place"):
        self.x = x
        self.manager = manager
        self.callbacks = []

    def winfo_manager(self):
        return self.manager

    def place_info(self):
        return {"x": str(self.x)}

    def place_configure(self, **kwargs):
        self.x = kwargs["x"]

    def after(self, delay, callback):
        self.callbacks.append((delay, callback))

    def run_next(self):
        _, callback = self.callbacks.pop(0)
        callback()


class SlideInTests(unittest.TestCase):
    def test_slides_to_original_place_x_with_eased_steps(self):
        widget = FakePlacedWidget(x=40)

        slide_in(widget, distance=10, steps=2, delay=5)

        self.assertEqual(widget.x, 30)
        self.assertEqual(widget.callbacks[0][0], 5)
        widget.run_next()
        self.assertGreater(widget.x, 30)
        self.assertLess(widget.x, 40)
        widget.run_next()
        self.assertEqual(widget.x, 40)
        self.assertFalse(widget._slide_in_active)

    def test_repeated_calls_cancel_old_steps_without_drifting(self):
        widget = FakePlacedWidget(x=40)

        slide_in(widget, distance=10, steps=2, delay=0)
        stale_callback = widget.callbacks.pop(0)[1]
        slide_in(widget, distance=6, steps=2, delay=0)
        stale_callback()

        self.assertEqual(widget.x, 34)
        widget.run_next()
        widget.run_next()
        self.assertEqual(widget.x, 40)

    def test_non_place_managed_widget_is_left_unchanged(self):
        widget = FakePlacedWidget(x=40, manager="pack")

        slide_in(widget)

        self.assertEqual(widget.x, 40)
        self.assertEqual(widget.callbacks, [])

    def test_invalid_timing_is_rejected(self):
        with self.assertRaises(ValueError):
            slide_in(FakePlacedWidget(), steps=0)
        with self.assertRaises(ValueError):
            slide_in(FakePlacedWidget(), delay=-1)
