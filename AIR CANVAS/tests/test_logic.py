"""Unit tests for the UI-free parts of Air Canvas."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import (  # noqa: E402
    DrawingCanvas,
    PointSmoother,
    landmarks_to_gesture,
    map_point,
)


def hand(index: bool = False, middle: bool = False, ring: bool = False,
         pinky: bool = False):
    """Build 21 synthetic landmarks; folded fingers sit near the palm."""
    points = [(0.5, 0.9, 0.0)] * 21
    points[0] = (0.5, 0.9, 0.0)   # wrist
    points[9] = (0.5, 0.6, 0.0)   # palm / scale reference

    fingers = (
        (6, 8, 0.5, 0.54, 0.45, index),
        (10, 12, 0.54, 0.58, 0.44, middle),
        (14, 16, 0.46, 0.42, 0.44, ring),
        (18, 20, 0.44, 0.40, 0.46, pinky),
    )
    for joint, tip, x_joint, x_tip, y_joint, extended in fingers:
        points[joint] = (x_joint, y_joint, 0.0)
        points[tip] = (x_tip, 0.28 if extended else 0.72, 0.0)
    return points


class GestureTests(unittest.TestCase):
    def test_index_only_is_draw(self):
        gesture, tip = landmarks_to_gesture(hand(index=True))
        self.assertEqual(gesture, "draw")
        self.assertAlmostEqual(tip[0], 0.54)
        self.assertAlmostEqual(tip[1], 0.28)

    def test_index_and_middle_is_move(self):
        gesture, _ = landmarks_to_gesture(hand(index=True, middle=True))
        self.assertEqual(gesture, "move")

    def test_fist_is_pause(self):
        gesture, _ = landmarks_to_gesture(hand())
        self.assertEqual(gesture, "pause")

    def test_mixed_fingers_is_idle(self):
        gesture, _ = landmarks_to_gesture(hand(index=True, ring=True))
        self.assertEqual(gesture, "idle")

    def test_short_landmark_list_is_safe(self):
        gesture, tip = landmarks_to_gesture([(0.5, 0.5, 0.0)])
        self.assertEqual(gesture, "none")
        self.assertIsNone(tip)


class MappingTests(unittest.TestCase):
    def test_corners_use_margin(self):
        self.assertEqual(map_point(0, 0, 780, 430, 10), (10, 10))
        self.assertEqual(map_point(1, 1, 780, 430, 10), (770, 420))

    def test_out_of_range_is_clamped(self):
        self.assertEqual(map_point(-1, 2, 780, 430, 10), (10, 420))


class SmootherTests(unittest.TestCase):
    def test_first_point_is_exact(self):
        smoother = PointSmoother()
        self.assertEqual(smoother.update((0.2, 0.3)), (0.2, 0.3))

    def test_smoothing_moves_toward_target(self):
        smoother = PointSmoother(alpha=0.5)
        smoother.update((0.0, 0.0))
        x, _ = smoother.update((0.1, 0.0))
        self.assertAlmostEqual(x, 0.05)

    def test_jump_resets(self):
        smoother = PointSmoother()
        smoother.update((0.1, 0.1))
        self.assertEqual(smoother.update((0.9, 0.9)), (0.9, 0.9))


class CanvasTests(unittest.TestCase):
    def test_empty_canvas_has_no_ink(self):
        canvas = DrawingCanvas(80, 60)
        self.assertTrue(canvas.is_empty())
        self.assertFalse(canvas.undo())

    def test_draw_and_undo(self):
        canvas = DrawingCanvas(80, 60)
        canvas.begin_stroke()
        canvas.line((10, 10), (40, 40), "#000000", 3)
        self.assertFalse(canvas.is_empty())
        self.assertTrue(canvas.undo())
        self.assertTrue(canvas.is_empty())

    def test_clear_and_undo_restores(self):
        canvas = DrawingCanvas(80, 60)
        canvas.begin_stroke()
        canvas.dot((20, 20), "#ff0000", 6)
        canvas.clear()
        self.assertTrue(canvas.is_empty())
        canvas.undo()
        self.assertFalse(canvas.is_empty())

    def test_save_writes_png(self):
        canvas = DrawingCanvas(40, 30)
        canvas.begin_stroke()
        canvas.dot((10, 10), "#123456", 4)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.png"
            canvas.save(path)
            self.assertTrue(path.exists())
            self.assertGreater(path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
