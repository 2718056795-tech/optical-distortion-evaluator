from pathlib import Path
import unittest
from dataclasses import replace

import numpy as np

from engine import Curve, LINE_LASER_LIMIT_PX, evaluate_line_laser, parse_input


def curve(field, distortion):
    return Curve('0', 'sample.txt', 'TXT', '0.405 μm', 1, len(field),
                 '归一化半径', '畸变 (%)', field, distortion, 'normalized', 'percent')


class LineLaserTests(unittest.TestCase):
    def test_distortion_and_pixel_maxima_are_independent(self):
        c = curve([0, .01, .02, .98, .99, 1], [0, .001, 0, 0, -.0004, 0])
        result = evaluate_line_laser(c)
        self.assertEqual((result['segments'], result['sampled_segments']), (50, 2))
        self.assertEqual((result['pp_interval'], result['pp_rho']), ((0, .02), .01))
        self.assertEqual((result['px_interval'], result['px_rho']), ((.98, 1), .99))
        self.assertAlmostEqual(result['max_error_pp'], .001)
        self.assertAlmostEqual(result['max_error_px'], .00792)
        self.assertTrue(result['passed'])

    def test_last_partial_segment_preserves_pixel_scale_and_threshold(self):
        c = curve([0, .4, .8, .9, 1.], [0, 0, 0, .2, 0])
        result = evaluate_line_laser(c, .4, 4)
        self.assertEqual((result['segments'], result['sampled_segments']), (3, 1))
        self.assertEqual(result['px_interval'], (.8, 1))
        self.assertAlmostEqual(result['max_error_px'], .018)
        self.assertFalse(result['passed'])
        exact = curve([0, .5, 1], [0, 2, 0])
        self.assertEqual(evaluate_line_laser(exact, 1., 1)['max_error_px'], LINE_LASER_LIMIT_PX)
        self.assertTrue(evaluate_line_laser(exact, 1., 1)['passed'])

    def test_decimal_pixel_limit_roundoff_is_inclusive(self):
        fields = [i / 100 for i in range(101)]
        distortion = [.5] * 101
        for center, expected, passes in [(.55, .01, True), (.5500005, .0100001, False)]:
            distortion[1] = center
            with self.subTest(center=center):
                result = evaluate_line_laser(curve(fields, distortion))
                self.assertAlmostEqual(result['max_error_px'], expected, places=14)
                self.assertEqual(result['passed'], passes)

    def test_boundaries_are_interpolated_and_never_extrapolated(self):
        # First available radius is .2, so evaluating the segment containing .21 would extrapolate.
        c = curve([.2, .21, .3, .4, .44, 1], [12, 20, 2, 4, 4, 4])
        result = evaluate_line_laser(c, .25, 1)
        self.assertEqual((result['segments'], result['sampled_segments']), (4, 1))
        self.assertEqual(result['pp_interval'], (.25, .5))
        # Left edge between .21 (20) and .30 (2) gives 12; right edge 4.
        self.assertAlmostEqual(result['max_error_pp'], 8.4)
        self.assertEqual(result['pp_rho'], .3)

    def test_roundoff_at_exact_boundaries_never_counts_as_interior(self):
        c = curve([i / 10 for i in range(11)], [i * i for i in range(11)])
        with self.assertRaisesRegex(ValueError, '段内'):
            evaluate_line_laser(c, .1)

    def test_angle_normalization_folded_radii_and_explicit_units(self):
        angles = np.rad2deg(np.arctan(np.array([0., -.5, .5, 1]) * .2))
        c = curve(angles, [0, .0002, .0006, 0])
        result = evaluate_line_laser(replace(c, radius_kind='angle', unit='fraction'), 1, 40.)
        self.assertAlmostEqual(result['pp_rho'], .5)
        self.assertAlmostEqual(result['max_error_pp'], .06)
        self.assertAlmostEqual(result['max_error_px'], .012)
        self.assertFalse(result['passed'])

    def test_txt_405nm_edge_regression(self):
        # D = 0.5 * rho**2 minus .00017 at rho=.99, giving a unique .00022 peak.
        path = Path(__file__).resolve().parents[1] / 'examples' / 'laser-405nm.txt'
        imported, = parse_input(path.read_bytes(), path.name)
        result = evaluate_line_laser(imported)
        self.assertEqual((result['segments'], result['sampled_segments']), (50, 50))
        self.assertEqual(result['px_interval'], (.98, 1.))
        self.assertAlmostEqual(result['px_rho'], .99)
        self.assertAlmostEqual(result['max_error_pp'], .00022, places=12)
        self.assertAlmostEqual(result['max_error_px'], .004356, places=12)

    def test_invalid_settings_or_inputs(self):
        good = curve([0, .5, 1], [0, 1, 0])
        for step, pixels in [(0, 40), (1.01, 40), (1e-8, 40), (np.nan, 40),
                             (.01, -1), (.02, np.inf), (.1, False)]:
            with self.subTest(step=step, pixels=pixels), self.assertRaises(ValueError):
                evaluate_line_laser(good, step, pixels)
        for bad in [replace(good, radius_kind='width'), replace(good, unit='unknown'),
                    replace(good, first=[0, 0, 0]), replace(good, raw=[1, 2]),
                    replace(good, raw=[0, np.nan, 0]), replace(good, first=[0, 90, 100], radius_kind='angle')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                evaluate_line_laser(bad, 1)

