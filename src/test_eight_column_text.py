import unittest

from engine import UnitChoiceRequired, parse_input
from model import Collection


def eight_column_text(first_field='30', first_second='1.20'):
    rows = [
        (first_field, first_second, '-0.2'),
        ('0.40', '1.60', '-0.4'),
        ('0.80', '3.20', '-1.0'),
        ('1.00', '4.00', '-0.6'),
    ]
    return '\n'.join(f'{first} \t {second} 0.01 0.02 0.00 0.01 0.02  {last}' for first, second, last in rows)


class EightColumnTextTests(unittest.TestCase):
    def test_pasted_text_restores_only_the_verified_clipped_field(self):
        model = Collection()
        text = eight_column_text()
        with self.assertRaises(UnitChoiceRequired) as prompt:
            model.add_text(text, '试样')
        self.assertEqual(prompt.exception.kind, 'distortion')
        self.assertFalse(model.items)

        dataset, = model.add_text(text, '试样', unit_choices={prompt.exception.key: 'percent'})
        wave, = dataset.own_waves()
        self.assertEqual(wave, '未标注波长')
        self.assertEqual(dataset.curves[wave].first, [.30, .40, .80, 1.00])
        result = dataset.result(wave)
        self.assertEqual(result['radius'], 'normalized')
        self.assertEqual(result['dmax'], 1.)
        self.assertEqual([sample[0] for sample in result['samples']], [.30, .40, .80, 1.00])
        self.assertEqual(result['turns']['points'][0]['rho'], .80)

    def test_suspicious_first_field_is_reported_when_scale_does_not_confirm_it(self):
        text = eight_column_text(first_second='1.30')
        with self.assertRaisesRegex(ValueError, '第 1 行的归一化视场超出'):
            parse_input(text.encode(), 'sample.txt')

    def test_file_with_complete_fields_can_declare_its_unit(self):
        text = '畸变单位是百分比\n' + eight_column_text(first_field='0.30')
        dataset, = Collection().add_bytes(text.encode(), 'source.txt')
        self.assertEqual(dataset.row_result()['radius'], 'normalized')
        self.assertEqual(dataset.row_result()['dmax'], 1.)

    def test_explicit_angle_header_keeps_angle_interpretation(self):
        text = 'Angle (deg)   Other data   Distortion (%)\n' + eight_column_text(first_field='0.30')
        dataset, = Collection().add_bytes(text.encode(), 'source.txt')
        result = dataset.row_result()
        self.assertEqual(result['radius'], 'angle')
        self.assertNotEqual(result['samples'][2][0], .8)


    def test_native_code_v_header_keeps_wavelengths_and_excludes_other_tables(self):
        header = (' RELATIVE       ANGLE      X-FOCUS      Y-FOCUS      X-FOCUS      Y-FOCUS      DISTORTION\n'
                  ' FIELD HEIGHT   (DEG)     AT THE IMAGE SURFACE    (DISPLACED BY 0.00)       (PER CENT)\n')
        rows = (' 0.00  0.00  0.10  0.20  0.10  0.20   0.00\n'
                ' 0.40  8.28  0.10  0.20  0.10  0.20  -0.30\n'
                ' 0.80 16.23  0.10  0.20  0.10  0.20  -1.00\n'
                ' 1.00 20.00  0.10  0.20  0.10  0.20  -0.60\n')
        other = (' LONGITUDINAL SPHERICAL ABERRATION\n'
                 ' RELATIVE 656.3 NM 546.1 NM\n PUPIL HEIGHT\n'
                 ' 0.0 10 8\n 0.5 20 16\n 1.0 30 24\n')
        text = (other + ' WAVELENGTH 656.3 NM\n' + header + rows + ' Units of focus are MILLIMETERS\n'
                + other + ' WAVELENGTH 546.1 NM\n' + header + eight_column_text(first_field='0.30'))
        dataset, = Collection().add_bytes(text.encode(), 'fie.txt')
        self.assertEqual(dataset.own_waves(), ['0.5461 μm', '0.6563 μm'])
        for wave in dataset.own_waves():
            result = dataset.result(wave)
            self.assertEqual(result['radius'], 'normalized')
            self.assertEqual(result['n'], 4)
            self.assertEqual(result['dmax'], 1.)
            self.assertEqual(result['turns']['points'][0]['rho'], .80)

    def test_scan_linearity_is_not_imported_as_distortion(self):
        text = ('RELATIVE ANGLE IMAGE REFERENCE ERROR LOCAL ERROR\n'
                'FIELD ANGLE (DEGREES) HEIGHT IMAGE HEIGHT (PERCENT) (PERCENT)\n'
                '0.0 0.0 0.0 0.0 0.0 0.0\n0.5 1.0 2.0 3.0 4.0 5.0\n1.0 2.0 3.0 4.0 5.0 6.0\n')
        with self.assertRaisesRegex(ValueError, '扫描线性度表'):
            parse_input(text.encode(), 'scan.txt')
