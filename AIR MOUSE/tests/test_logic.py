"""Unit tests for the UI-free parts of Air Mouse."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import (  # noqa: E402
    ClickController,
    ScrollAccumulator,
    analyze_hand,
    map_to_screen,
)


def hand(index=False, middle=False, ring=False, pinky=False,
         thumb=(0.15, 0.55)):
    """Build 21 synthetic landmarks; folded fingers sit near the palm."""
    points = [(0.5, 0.9, 0.0)] * 21
    points[0] = (0.5, 0.9, 0.0)   # wrist
    points[9] = (0.5, 0.6, 0.0)   # palm / scale reference
    points[4] = (thumb[0], thumb[1], 0.0)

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
    def test_index_only_moves(self):
        pose = analyze_hand(hand(index=True))
        self.assertEqual(pose.gesture, "move")
        self.assertAlmostEqual(pose.tip[0], 0.54)

    def test_thumb_index_pinch_left_clicks(self):
        pose = analyze_hand(hand(index=True, thumb=(0.55, 0.30)))
        self.assertEqual(pose.gesture, "left")

    def test_thumb_middle_pinch_right_clicks(self):
        pose = analyze_hand(hand(middle=True, thumb=(0.59, 0.30)))
        self.assertEqual(pose.gesture, "right")

    def test_fist_stops_before_pinch(self):
        pose = analyze_hand(hand(thumb=(0.5, 0.72)))
        self.assertEqual(pose.gesture, "stop")

    def test_two_fingers_scroll(self):
        pose = analyze_hand(hand(index=True, middle=True))
        self.assertEqual(pose.gesture, "scroll")

    def test_open_hand_is_palm(self):
        pose = analyze_hand(hand(index=True, middle=True, ring=True, pinky=True))
        self.assertEqual(pose.gesture, "palm")

    def test_missing_landmarks_is_safe(self):
        pose = analyze_hand([])
        self.assertEqual(pose.gesture, "none")
        self.assertIsNone(pose.tip)


class MappingTests(unittest.TestCase):
    def assertPoint(self, got, want):
        self.assertAlmostEqual(got[0], want[0])
        self.assertAlmostEqual(got[1], want[1])

    def test_corners(self):
        self.assertPoint(map_to_screen(0.2, 0.2, 1000, 500, 0.2), (0, 0))
        self.assertPoint(map_to_screen(0.8, 0.8, 1000, 500, 0.2), (999, 499))

    def test_clamps_outside_zone(self):
        self.assertPoint(map_to_screen(0.0, 1.0, 1000, 500, 0.2), (0, 499))


class ClickTests(unittest.TestCase):
    def test_short_pinch_is_click(self):
        clicks = ClickController()
        self.assertEqual(clicks.update("left", 1.0), [])
        self.assertEqual(clicks.update("left", 1.2), [])
        self.assertEqual(clicks.update("move", 1.3), ["click"])

    def test_hold_pinch_drags_and_releases(self):
        clicks = ClickController(hold=0.4)
        self.assertEqual(clicks.update("left", 1.0), [])
        self.assertEqual(clicks.update("left", 1.5), ["down"])
        self.assertEqual(clicks.update("left", 1.6), [])
        self.assertEqual(clicks.update("move", 1.7), ["up"])
        self.assertEqual(clicks.update("move", 1.8), [])

    def test_right_click_needs_release(self):
        clicks = ClickController(right_cooldown=0.5)
        self.assertEqual(clicks.update("right", 1.0), ["right"])
        self.assertEqual(clicks.update("right", 1.2), [])
        self.assertEqual(clicks.update("right", 2.0), [])
        self.assertEqual(clicks.update("idle", 2.1), [])
        self.assertEqual(clicks.update("right", 2.2), ["right"])

    def test_reset_releases_drag(self):
        clicks = ClickController(hold=0.2)
        clicks.update("left", 0.0)
        self.assertEqual(clicks.update("left", 0.5), ["down"])
        self.assertEqual(clicks.reset(), ["up"])
        self.assertEqual(clicks.reset(), [])


class ScrollTests(unittest.TestCase):
    def test_hand_up_scrolls_up(self):
        wheel = ScrollAccumulator(step=0.03)
        self.assertEqual(wheel.feed(0.5), 0)
        self.assertEqual(wheel.feed(0.44), 2)
        self.assertEqual(wheel.feed(0.44), 0)

    def test_hand_down_scrolls_down(self):
        wheel = ScrollAccumulator(step=0.03)
        wheel.feed(0.44)
        self.assertEqual(wheel.feed(0.50), -2)

    def test_reset_clears_travel(self):
        wheel = ScrollAccumulator(step=0.03)
        wheel.feed(0.5)
        wheel.feed(0.49)
        wheel.reset()
        self.assertEqual(wheel.feed(0.4), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
