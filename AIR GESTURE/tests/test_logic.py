"""Unit tests for the pure gesture/smoothing logic and the UI drawing.

Run from the project folder:
    .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pinch_volume as pv  # noqa: E402


class HandSizeMappingTests(unittest.TestCase):
    def test_reference_width_endpoints(self) -> None:
        self.assertAlmostEqual(pv.hand_size_to_level(70, 640, 70, 180), 0.0)
        self.assertAlmostEqual(pv.hand_size_to_level(180, 640, 70, 180), 1.0)
        self.assertAlmostEqual(pv.hand_size_to_level(125, 640, 70, 180), 0.5)

    def test_clamped_outside_range(self) -> None:
        self.assertEqual(pv.hand_size_to_level(0, 640, 70, 180), 0.0)
        self.assertEqual(pv.hand_size_to_level(500, 640, 70, 180), 1.0)

    def test_scales_with_resolution(self) -> None:
        self.assertAlmostEqual(pv.hand_size_to_level(140, 1280, 70, 180), 0.0)
        self.assertAlmostEqual(pv.hand_size_to_level(250, 1280, 70, 180), 0.5)
        self.assertAlmostEqual(pv.hand_size_to_level(360, 1280, 70, 180), 1.0)

    def test_safe_for_bad_configuration(self) -> None:
        self.assertEqual(pv.hand_size_to_level(100, 0, 70, 180), 0.0)
        self.assertEqual(pv.hand_size_to_level(100, 640, 180, 70), 0.0)


def make_pinky_points(tip_ratio: float) -> np.ndarray:
    """PIP sits at distance 1 from the wrist, tip at ``tip_ratio``."""
    points = np.zeros((21, 2), dtype=np.float64)
    points[0] = (0.0, 0.0)      # wrist
    points[18] = (0.0, 1.0)     # pinky PIP
    points[20] = (0.0, tip_ratio)  # pinky tip
    return points


class PinkyLockTests(unittest.TestCase):
    def test_curled_pinky_is_folded(self) -> None:
        self.assertTrue(pv.pinky_is_folded(make_pinky_points(0.5), False))

    def test_extended_pinky_is_open(self) -> None:
        self.assertFalse(pv.pinky_is_folded(make_pinky_points(1.5), True))

    def test_hysteresis_holds_previous_state_in_band(self) -> None:
        self.assertTrue(pv.pinky_is_folded(make_pinky_points(1.0), True))
        self.assertFalse(pv.pinky_is_folded(make_pinky_points(1.0), False))

    def test_thresholds_are_inclusive(self) -> None:
        self.assertTrue(pv.pinky_is_folded(make_pinky_points(pv.PINKY_FOLD_RATIO), False))
        self.assertFalse(pv.pinky_is_folded(make_pinky_points(pv.PINKY_OPEN_RATIO), True))

    def test_degenerate_points_keep_previous_state(self) -> None:
        points = make_pinky_points(1.0)
        points[18] = points[0]
        self.assertTrue(pv.pinky_is_folded(points, True))
        self.assertFalse(pv.pinky_is_folded(points, False))


class SmoothingTests(unittest.TestCase):
    def test_matches_base_alpha_at_reference_fps(self) -> None:
        out = pv.smooth_toward(0.0, 0.05, 0.35, 1.0 / pv.TARGET_FPS)
        self.assertAlmostEqual(out, 0.0175)

    def test_frame_rate_independent(self) -> None:
        one_slow_step = pv.smooth_toward(0.0, 0.05, 0.35, 1.0 / 15.0)
        step = pv.smooth_toward(0.0, 0.05, 0.35, 1.0 / 30.0)
        two_fast_steps = pv.smooth_toward(step, 0.05, 0.35, 1.0 / 30.0)
        self.assertAlmostEqual(one_slow_step, two_fast_steps, places=9)

    def test_fast_move_gets_a_boost(self) -> None:
        out = pv.smooth_toward(0.0, 0.5, 0.35, 1.0 / pv.TARGET_FPS)
        self.assertAlmostEqual(out, 0.5 * (0.35 + pv.FAST_MOVE_BOOST))

    def test_full_alpha_reaches_target(self) -> None:
        self.assertAlmostEqual(pv.smooth_toward(0.0, 0.5, 1.0, 1.0 / 30.0), 0.5)

    def test_zero_dt_does_not_move(self) -> None:
        self.assertAlmostEqual(pv.smooth_toward(0.2, 0.8, 0.5, 0.0), 0.2)


class DrawingTests(unittest.TestCase):
    def test_all_widgets_draw_without_error(self) -> None:
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        pv.draw_volume_bar(frame, 0.65, False, target=0.7, show_target=True)
        state = pv.UiState(
            applied=0.65,
            target=0.7,
            adjusting=True,
            hand_seen=True,
            muted=False,
            fps=30.0,
        )
        pv.draw_hud(frame, state, "camera 0 (DirectShow)")
        self.assertGreater(int(frame.sum()), 0)

    def test_muted_bar_draws(self) -> None:
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        pv.draw_volume_bar(frame, 0.3, True)
        self.assertGreater(int(frame.sum()), 0)

    def test_gradient_cache_shape(self) -> None:
        gradient = pv._volume_gradient(100, 20)
        self.assertEqual(gradient.shape, (100, 20, 3))
        self.assertIs(gradient, pv._volume_gradient(100, 20))


if __name__ == "__main__":
    unittest.main()
