from pathlib import Path
import unittest

from engine import parse_input
from model import Collection


def distortion_table(wavelength_nm, peak):
    return f"""WAVELENGTH {wavelength_nm} NM

  RELATIVE      IMG HT      X-FOCUS      Y-FOCUS      X-FOCUS      Y-FOCUS      DISTORTION
FIELD HEIGHT                AT THE IMAGE SURFACE    (DISPLACED BY 0.000000)    (PER CENT)

  0.00 0.00 0.01 0.01 0.01 0.01  0.00
  0.40 1.92 0.02 0.02 0.02 0.02 -0.10
  0.80 3.84 0.03 0.03 0.03 0.03 -{peak}
  1.00 4.80 0.04 0.04 0.04 0.04 -0.04

Units of focus are MILLIMETERS
"""


def two_positions(first_title):
    # 405 nm first appears in POSITION 2, which also lists its common wavelengths in a different order.
    return '\n'.join((
        'ROTATIONALLY SYMMETRIC FIELD ABERRATIONS',
        f'POSITION 1   {first_title}'.rstrip(),
        distortion_table(450, '0.31'), distortion_table(530, '0.32'),
        'POSITION 2   700',
        distortion_table(405, '0.71'), distortion_table(530, '0.72'), distortion_table(450, '0.73'),
    )).encode('utf-8')


class CodeVPositionTests(unittest.TestCase):
    def test_wavelength_first_seen_in_second_position_stays_in_that_position(self):
        blob = two_positions('1000')
        curves = parse_input(blob, 'positions.txt')
        self.assertEqual(len(curves), 5)
        assignments = {
            (str(curve.position_number), curve.position_name, curve.wavelength): min(curve.raw)
            for curve in curves
        }
        self.assertEqual(assignments, {
            ('1', '1000', '0.45 μm'): -.31,
            ('1', '1000', '0.53 μm'): -.32,
            ('2', '700', '0.405 μm'): -.71,
            ('2', '700', '0.53 μm'): -.72,
            ('2', '700', '0.45 μm'): -.73,
        })
        first, second = Collection().add_bytes(blob, 'positions.txt', name='镜头')
        self.assertEqual([first.name, second.name], ['镜头 / 1000', '镜头 / 700'])
        self.assertEqual(first.own_waves(), ['0.45 μm', '0.53 μm'])
        self.assertEqual(second.own_waves(), ['0.405 μm', '0.45 μm', '0.53 μm'])
        for dataset, expected in ((first, [.31, .32]), (second, [.71, .73, .72])):
            self.assertEqual([dataset.result(w)['dmax'] for w in dataset.own_waves()], expected)

    def test_blank_position_title_uses_position_number(self):
        first, second = Collection().add_bytes(two_positions(''), 'no-title.txt', name='镜头')
        self.assertEqual(first.name, '镜头 / POSITION 1')
        self.assertEqual(second.name, '镜头 / 700')

    def test_six_position_example(self):
        report = Path(__file__).resolve().parents[1] / 'examples' / 'codev-positions.txt'
        datasets = Collection().add_bytes(report.read_bytes(), report.name, name='Demo')
        self.assertEqual(len(datasets), 6)
        for i, dataset in enumerate(datasets, 1):
            with self.subTest(position=i):
                self.assertEqual(dataset.name, f'Demo / {i * 200} mm')
                self.assertEqual(dataset.own_waves(), ['0.45 μm'])
                curve = dataset.curves['0.45 μm']
                self.assertEqual(str(curve.position_number), str(i))
                self.assertEqual(curve.first, [j / 10 for j in range(11)])
                self.assertAlmostEqual(dataset.result('0.45 μm')['dmax'], .1 * i)


if __name__ == '__main__':
    unittest.main()
