import unittest

import numpy as np

from engine import (consistency_from_curve, evaluate_consistency, evaluate_plot_consistency,
                    fit_curve, parse_input, prepare_consistency_curve)


def radial(r, d, f=1):
    return prepare_consistency_curve(r, d, f, coordinate_type='radius')


def txt(content):
    return parse_input(content.encode('utf-8'), 'optics.txt')


class PhysicalConsistencyTests(unittest.TestCase):
    def test_xy_radius_signed_average_and_physical_scale(self):
        curve = prepare_consistency_curve([[3, 4], [0, 0], [-4, 3], [0, -8]],
                                          [-1, 0, 3, -2], -10, coordinate_type='xy')
        np.testing.assert_allclose(curve.r, [0, .5, .8])
        np.testing.assert_allclose(curve.distortion_pct, [0, 1, -2])
        signed = radial([-5, 0, 5, -8], [-1, 0, 3, -2], 10)
        np.testing.assert_array_equal(curve.r, signed.r)
        np.testing.assert_array_equal(curve.distortion_pct, signed.distortion_pct)

    def test_peak_inside_overlap_at_one_otherwise_unsampled_knot(self):
        curves = [radial([0, .8, 2], [0, .8, 2]),
                  radial([.2, .433, 1.7], [1, 8, 1]),
                  radial([.3, .9, 3], [-2, -2, -90])]
        result = evaluate_consistency(curves)
        self.assertEqual(result['ranges'], [(0, 2), (.2, 1.7), (.3, 3)])
        self.assertEqual(result['overlap'], (.3, 1.7))
        # -90 lies outside the interval but its segment still crosses the upper endpoint.
        self.assertEqual(result['r'], 1.7)
        self.assertAlmostEqual(result['spread_pp'], 1.7 - (-2 - 88 * .8 / 2.1))
        curves[2] = radial([.3, .9, 3], [-2, -2, -2])
        result = evaluate_consistency(curves)
        self.assertEqual(result['r'], .433)
        np.testing.assert_allclose(result['values_pct'], [.433, 8, -2])
        self.assertEqual((result['min_index'], result['max_index'], result['spread_pp']), (2, 1, 10))

    def test_equal_profiles_report_distinct_rows_and_first_maximum(self):
        a = radial([0, 1], [-2, 2])
        result = evaluate_consistency([a, a])
        self.assertEqual((result['r'], result['spread_pp']), (0., 0.))
        self.assertNotEqual(result['min_index'], result['max_index'])

    def test_unusable_data(self):
        for r, d, f in [([0, 1], [0, 1], 0), ([0, 1], [0, 1], None),
                        ([0, 1], [0, 1], np.inf), ([0, 1], [0, np.nan], 2),
                        ([0, np.inf], [0, 1], 2), ([0], [0, 1], 2), ([-1, 1], [0, 1], 2)]:
            with self.subTest(r=r, d=d, f=f), self.assertRaises(ValueError):
                radial(r, d, f)
        a = radial([0, 1], [1, 2])
        for curves in ([a], [a, radial([1, 2], [0, 0])], [a, radial([4, 5], [0, 0])]):
            with self.assertRaises(ValueError):
                evaluate_consistency(curves)


class PhysicalTextTests(unittest.TestCase):
    def test_scoped_f_and_heights(self):
        header = 'Angle\tReal Height (mm)\tRef. Height (mm)\tDistortion (%)\n'
        curves = txt(''.join(
            f'Wavelength: {wave} nm\nDistortion focal length = {focus} mm\n' + header +
            '0\t0\t0\t0\n15\t1.01\t1\t1\n30\t2.04\t2\t2\n'
            for wave, focus in [(440, 4), (460, 5), (480, 6)]))
        self.assertEqual([c.distortion_focal_length for c in curves], [4, 5, 6])
        for c in curves:
            self.assertEqual((c.actual_heights[1], c.reference_heights[1]), (1.01, 1))
            self.assertAlmostEqual(consistency_from_curve(c).r[-1], 2 / c.distortion_focal_length)
            self.assertAlmostEqual(consistency_from_curve(c, coordinate_kind='actual').r[-1],
                                   2.04 / c.distortion_focal_length)

    def test_distinct_xy_coordinates_and_units_f_override_and_fraction(self):
        c, = txt('Focal length (cm) = -2\n'
                 'Angle\tReal X (mm)\tReal Y (mm)\tPredicted X (cm)\tPredicted Y (cm)\tDistortion (fraction)\n'
                 '0\t0\t0\t0\t0\t0\n1\t3\t4\t.6\t.8\t.003\n2\t4\t3\t.8\t.6\t-.001')
        actual = consistency_from_curve(c, coordinate_kind='actual')
        reference = consistency_from_curve(c)
        self.assertEqual(c.distortion_focal_length, -20.)
        np.testing.assert_allclose(actual.r, [0, .25])
        np.testing.assert_allclose(reference.r, [0, .5])
        np.testing.assert_allclose(reference.distortion_pct, [0, .1])
        np.testing.assert_allclose(consistency_from_curve(c, 10).r, [0, 1])

    def test_missing_metadata_preserves_original_raw_and_wave_isolation(self):
        header = 'Angle\tReal Height (mm)\tRef. Height (mm)\tDistortion (%)\n'
        c1, c2 = txt('Wavelength: 440 nm\nDistortion focal length = 2 cm\n' + header +
                     '0\t0\t0\t0\n15\t1\tBAD\t1\n30\t2\t2\t2\nWavelength: 450 nm\n' +
                     header + '0\t0\t0\t0\n15\t1\t1\t1\n30\t2\t2\t2')
        self.assertIsNone(c1.reference_heights)
        np.testing.assert_allclose(consistency_from_curve(c1, coordinate_kind='actual').r, [0, .05, .1])
        self.assertEqual(c1.first, [0, 15, 30])
        self.assertEqual(c1.raw, [0, 1, 2])
        self.assertIsNone(c2.distortion_focal_length)
        with self.assertRaises(ValueError):
            consistency_from_curve(c2)
        with self.assertRaises(ValueError):
            consistency_from_curve(c1)
        np.testing.assert_allclose(consistency_from_curve(c2, 5).r, [0, .2, .4])

    def test_missing_or_unscaled_columns(self):
        for header in ('Angle\tReal X (mm)\tDistortion (%)',
                       'Angle\tReal Height\tDistortion (%)',
                       'Angle\tReal Height (px)\tDistortion (%)'):
            c, = txt(header + '\n0\t0\t0\n1\t1\t1\n2\t2\t2')
            with self.assertRaises(ValueError):
                consistency_from_curve(c, 10, coordinate_kind='actual')
            self.assertEqual(c.raw, [0, 1, 2])
        c, = txt('Angle\tDistortion (%)\n0\t0\n1\t1\n2\t2')
        with self.assertRaises(ValueError):
            consistency_from_curve(c, 10)


class PlotConsistencyTests(unittest.TestCase):
    def test_only_original_columns_and_shared_display_height(self):
        # Shuffled inputs, duplicated equal heights and different sample limits.
        a = [[.85, -2, -300], [.45, 6, -300], [.15, 0, 200], [.45, 2, 500]]
        b = [[0., 20, 0], [.15, -1, 100], [.85, -1, 100], [1., -90, 0]]
        result, curves = evaluate_plot_consistency([a, b])
        np.testing.assert_allclose(curves[0].r, [.15, .45, .85])
        np.testing.assert_allclose(curves[0].distortion_pct, [0., 4., -2.])
        self.assertEqual(result['r'], .45)
        self.assertEqual(result['spread_pp'], 5.)
        self.assertEqual(result['overlap'], (.15, .85))
        self.assertEqual(result['ranges'], [(.15, .85), (0., 1.)])
        self.assertEqual(result['values_pct'], [4., -1.])
        self.assertEqual((result['min_index'], result['max_index']), (1, 0))

    def test_real_fit_samples_at_different_field_angles_and_without_image_metadata(self):
        header = 'Angle\tDistortion (%)\n'
        a, = txt(header + '0\t0\n10\t0.2\n20\t1.0')
        b, = txt(header + '0\t0\n15\t0.2\n30\t0.5')
        af, bf = fit_curve(a), fit_curve(b)
        result, curves = evaluate_plot_consistency([af['samples'], bf['samples']])
        self.assertEqual(result['r'], 1.)
        self.assertEqual(result['spread_pp'], .5)
        self.assertEqual(result['values_pct'], [1., .5])
        for prepared, fitted in zip(curves, [af, bf]):
            np.testing.assert_allclose(prepared.r, [row[0] for row in fitted['samples']])
            np.testing.assert_allclose(prepared.distortion_pct, [row[1] for row in fitted['samples']])

    def test_invalid_input_and_disjoint_plot_intervals(self):
        valid = [[.0, 0], [.5, 1]]
        for rows in ([valid], [valid, [[.5, 0], [1., 1]]],
                     [valid, [[-.1, 0], [1, 1]]], [valid, [[0, 0], [1.1, 1]]],
                     [valid, [[np.nan, 1], [.5, 0]]], [valid, [[0, np.inf], [1, 1]]],
                     [valid, [[0, 1], [0, 2]]], [valid, [[1], [0, 0]]], [valid, []]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                evaluate_plot_consistency(rows)


if __name__ == '__main__':
    unittest.main()
