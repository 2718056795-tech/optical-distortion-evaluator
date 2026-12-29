"""Read-only input parsing and two-term radial distortion fitting."""
from dataclasses import dataclass
from io import BytesIO, StringIO
import csv
import math
import re
from decimal import Decimal
import numpy as np
from openpyxl import load_workbook

NUMBER = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"
NORMALIZED_FIELD_HEADER = '归一化视场'
_CODEV_POSITION = re.compile(r'^\s*POSITION\s+(\d+)(?:\s+(.*?))?\s*$', re.I)


class UnitChoiceRequired(ValueError):
    def __init__(self, kind, key, context, conflict=False):
        self.kind = kind
        self.key = key
        self.context = context
        self.conflict = conflict
        super().__init__(f'{context} 的单位' + ('标注冲突' if conflict else '未标明'))


def distortion_unit_hints(text):
    hints = set()
    if re.search(r'[%％]|百分(?:数|比)|\bpercent(?:age)?\b', text, re.I):
        hints.add('percent')
    if re.search(r'小数|无量纲|(?<!百分)比例(?!尺)|\b(?:fractions?|fractional|ratios?|dimensionless|decimals?)\b', text, re.I):
        hints.add('fraction')
    return hints


def resolve_data_unit(hints, allowed, kind, key, context, decisions):
    if len(hints) == 1:
        return next(iter(hints))
    if decisions.get(key) in allowed:
        return decisions[key]
    raise UnitChoiceRequired(kind, key, context, conflict=len(hints) > 1)


def wavelength_label(value, unit):
    nm = unit.lower() in ('nm', '纳米', 'nanometer', 'nanometers', 'nanometre', 'nanometres')
    micron = Decimal(value) / (1000 if nm else 1)
    if not micron.is_finite() or micron <= 0:
        raise ValueError('波长必须是正数。')
    return f'{format(micron.normalize(), "f")} μm'


def number(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('空白或非数值')
    text = str(value).strip().replace('\t', '')
    out = float(text)
    if not math.isfinite(out):
        raise ValueError('数据包含无穷大或非数值')
    return out


@dataclass
class Curve:
    id: str
    filename: str
    sheet: str
    wavelength: str
    start: int
    end: int
    first_header: str
    last_header: str
    first: list
    raw: list
    radius_kind: str
    unit: str
    actual_heights: list = None
    distortion_focal_length: float = None
    reference_heights: list = None
    actual_xy: list = None
    reference_xy: list = None
    position_number: str = ''
    position_name: str = ''

    def info(self):
        arrays = ('first', 'raw', 'actual_heights', 'reference_heights', 'actual_xy', 'reference_xy')
        return {k: v for k, v in self.__dict__.items() if k not in arrays} | {'n': len(self.raw)}


_LENGTH_UNITS = {
    'mm': 1., '毫米': 1., 'millimeter': 1., 'millimetre': 1.,
    'cm': 10., '厘米': 10., 'centimeter': 10., 'centimetre': 10.,
    'm': 1000., '米': 1000., 'meter': 1000., 'metre': 1000.,
    'μm': .001, 'um': .001, '微米': .001, 'micrometer': .001, 'micrometre': .001, 'micron': .001,
    'in': 25.4, 'inch': 25.4, 'inches': 25.4, '英寸': 25.4,
}
_GEOMETRY_LABEL = re.compile(
    r'^(实际|真实|实部|实|预测|参考|理想|actual|real|ref\.?|reference|pred\.?|predicted|ideal)'
    r'\s*(?:image\s+|ray\s+|像面\s*)?(height|像高|高度|[xy])'
    r'(?:\s*坐标|\s+coord(?:inate)?)?\s*(.*)$', re.I)
_FOCAL_LINE = re.compile(
    r'^\s*(?:畸变焦距|有效焦距|焦距|(?:(?:distortion|effective)\s+)?focal\s+length)\s*(?:[（(]([^()（）]+)[）)])?\s*[:：=]\s*('
    + NUMBER + r')\s*(.*?)\s*$', re.I)
_HEIGHT_UNIT_LINE = re.compile(
    r'^\s*(?:高度单位|像高单位|(?:image\s+)?heights?(?:\s+units?)?|units?\s+of\s+(?:image\s+)?height)'
    r'\s*(?:是|为|[:：=]|\bare\s+(?:in\s+)?|\bis\s+(?:in\s+)?|\bin\s+)\s*(.*?)\s*$', re.I)


def _mm_factor(label):
    unit = label.strip(' \t()（）[]【】.。').casefold().replace('µ', 'μ')
    return _LENGTH_UNITS.get(unit, _LENGTH_UNITS.get(unit.rstrip('s')))


def _geometry_table_header(line, default_scale):
    cols = line.strip().split('\t') if '\t' in line else re.split(r'\s{2,}', line.strip())
    fields = {}
    for col, title in enumerate(cols[:-1]):
        label = _GEOMETRY_LABEL.fullmatch(title.strip())
        if label:
            kind = 'actual' if label[1].lower() in ('实际', '真实', '实部', '实', 'actual', 'real') else 'reference'
            axis = label[2].lower()
            field = (kind, axis if axis in ('x', 'y') else 'height')
            scale = _mm_factor(label[3]) if label[3] else default_scale
            fields[field] = (col, scale) if field not in fields and scale is not None else None
    return len(cols), {key: pair for key, pair in fields.items() if pair is not None}


def _physical_columns(curve, lines, width, fields):
    result = {key: [] for key in fields}
    row = 0
    for line in lines:
        parts = line.strip().split('\t') if '\t' in line else line.split()
        if not parts:
            continue
        if len(parts) > 1 and parts[-1].strip() in ('%', '％'):
            parts.pop()
        try:
            first = number(parts[0])
            distortion = number(parts[-1].strip().rstrip('%％'))
        except (ValueError, TypeError):
            continue
        if (len(parts) != width or row >= len(curve.first)
                or first != curve.first[row] or distortion != curve.raw[row]):
            return {}
        for key in list(result):
            col, scale = fields[key]
            try:
                v = number(parts[col]) * scale
                if not math.isfinite(v):
                    raise ValueError
                result[key].append(v)
            except (ValueError, TypeError):
                del result[key]
        row += 1
    return result if row == len(curve.first) else {}


def _txt_geometry(curves, lines):
    """Keep physical-coordinate columns aligned with original samples, separately from the fit."""
    previous_end = 0
    default_scale = None
    for curve in curves:
        focal = focal_unit = table = None
        for line in lines[previous_end:curve.start - 1]:
            if re.match(r'^\s*(?:文件|file)\s*[:：]', line, re.I):
                default_scale = None
            decl = _HEIGHT_UNIT_LINE.match(line)
            if decl:
                default_scale = _mm_factor(decl[1])
            if re.search(r'(?:波长|wavelength)\s*[:：]?\s*' + NUMBER, line, re.I):
                focal = focal_unit = table = None
            match = _FOCAL_LINE.match(line)
            if match:
                focal = float(match[2])
                units = [s for s in (match[1], match[3]) if s and s.strip(' .。')]
                factors = [_mm_factor(s) for s in units]
                focal_unit = default_scale
                if factors:
                    focal_unit = factors[0] if all(u == factors[0] for u in factors) else None
            if re.search(r'畸变|distortion', line, re.I):
                table = _geometry_table_header(line, default_scale)
        if focal_unit is not None and focal is not None:
            focal_mm = focal * focal_unit
            if math.isfinite(focal_mm) and focal_mm != 0.:
                curve.distortion_focal_length = focal_mm
        if table is not None and table[1]:
            columns = _physical_columns(curve, lines[curve.start - 1:curve.end], *table)
            for kind in ('actual', 'reference'):
                setattr(curve, kind + '_heights', columns.get((kind, 'height')))
                xs, ys = columns.get((kind, 'x')), columns.get((kind, 'y'))
                if xs is not None and ys is not None:
                    setattr(curve, kind + '_xy', list(zip(xs, ys)))
        previous_end = curve.end


def _codev_fie_rows(lines):
    """Extract CODE V Field Curves tables while preserving source line numbers."""
    rows = [[] for _ in lines]
    wavelength = None
    in_distortion = found_distortion = found_scan_linearity = False
    for index, line in enumerate(lines):
        if _CODEV_POSITION.fullmatch(line):
            rows[index] = [line]
            wavelength = None
            in_distortion = False
            continue
        if re.match(r'^\s*WAVELENGTH\s*[:=]?\s*' + NUMBER, line, re.I):
            wavelength = index
            in_distortion = False
            continue
        if re.match(r'^\s*RELATIVE\b', line, re.I):
            in_distortion = False
            continuation = lines[index + 1] if index + 1 < len(lines) else ''
            has_field_height = (re.search(r'RELATIVE\s+FIELD\s+HEIGHT\b', line, re.I)
                                or re.match(r'^\s*FIELD\s+HEIGHT\b', continuation, re.I))
            if has_field_height and re.search(r'\bDISTORTION\b', line, re.I):
                if wavelength is not None:
                    rows[wavelength] = [lines[wavelength].replace('=', ':', 1)]
                rows[index] = [NORMALIZED_FIELD_HEADER, 'Distortion (%)']
                in_distortion = found_distortion = True
                continue
            if re.search(r'\bLOCAL\s+ERROR\b', line, re.I):
                found_scan_linearity = True
        if in_distortion and line.strip():
            cells = line.split()
            if len(cells) > 1 and cells[-1] in ('%', '％'):
                cells[-2:] = [cells[-2] + '%']
            if len(cells) in (7, 8) and re.fullmatch(NUMBER, cells[0]):
                rows[index] = [cells[0], cells[-1]]
            elif not re.match(r'^\s*FIELD\s+HEIGHT\b|^\s*[-=]+\s*$', line, re.I):
                in_distortion = False
    if found_scan_linearity and not found_distortion:
        raise ValueError('这是 CODE V 扫描线性度表。请导入 Field Curves (FIE) 中末列为 DISTORTION 的畸变表。')
    return rows if found_distortion else None


def _eight_column_field(lines, points):
    """Recognize a normalized field table without an explicit field-angle header."""
    fields = [point[1] for point in points]
    if any(not 0 <= field <= 1 for field in fields[1:]):
        return None

    columns = []
    for line, *_ in points:
        cells = lines[line - 1].split()
        if cells[-1] in ('%', '％'):
            cells.pop()
        if len(cells) != 8 or any(not re.fullmatch(NUMBER, cell) for cell in cells[:-1]):
            return None
        columns.append(cells)

    if 0 <= fields[0] <= 1:
        return fields

    # A pasted first row may have lost its leading "0.". Restore it only when
    # every complete row and the repaired row agree with the second-column scale.
    if len(fields) < 4 or not 0 < fields[1] < fields[-1] == 1:
        return None
    if any(right <= left for left, right in zip(fields[1:], fields[2:])):
        return None
    scale = float(columns[-1][1])
    second = [float(row[1]) for row in columns]
    if not math.isfinite(scale) or scale <= 0:
        return None
    if not all(math.isclose(scale * field, value, rel_tol=1e-9, abs_tol=1e-12)
               for field, value in zip(fields[1:], second[1:])):
        return None
    first = fields[0] / 100
    if (not re.fullmatch(r'[1-9][0-9]', columns[0][0]) or not first < fields[1]
            or not math.isclose(scale * first, second[0], rel_tol=1e-9, abs_tol=1e-12)):
        raise ValueError(f'TXT 第 {points[0][0]} 行的归一化视场超出 0～1，请核对第一列。')
    return [first, *fields[1:]]


def parse_input(blob, filename, unit_choices=None):
    """Numerical samples are ALWAYS first and last columns only.

    Other cells may provide table boundaries; metadata supplies wavelength labels.
    No real/predicted height, displacement, or focal length enters the fit.
    """
    if len(blob) > 40 * 1024 * 1024:
        raise ValueError('文件超过 40 MB，请只保留畸变数据后导入。')
    native_fie = False
    suffix = filename.lower().rsplit('.', 1)[-1]
    if suffix in ('xlsx', 'xlsm'):
        wb = load_workbook(BytesIO(blob), read_only=True, data_only=True)
        tables = []
        try:
            for ws in wb:
                if ws.max_row and ws.max_row > 200000:
                    raise ValueError('单个 Sheet 超过 20 万行，请缩小数据范围。')
                tables.append((ws.title, list(ws.iter_rows(values_only=True))))
        finally:
            wb.close()
    elif suffix in ('csv', 'tsv', 'txt'):
        encodings = ('utf-16',) if blob.startswith((b'\xff\xfe',b'\xfe\xff')) else ('utf-8-sig', 'gb18030')
        for encoding in encodings:
            try:
                content = blob.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError('文本编码无法识别，请保存为 UTF-8 CSV。')
        if suffix == 'txt':
            text_lines = content.splitlines()
            rows = _codev_fie_rows(text_lines)
            native_fie = rows is not None
            if rows is None:
                rows = []
                for line in text_lines:
                    tokens = line.split()
                    if len(tokens) >= 2 and re.fullmatch(NUMBER, tokens[0]):
                        last = tokens[-2] + '%' if tokens[-1] in ('%', '％') else tokens[-1]
                        rows.append([tokens[0], last])
                        continue
                    cells = line.split('\t') if '\t' in line else re.split(r'\s{2,}',line.strip())
                    cells = [s.strip() for s in cells]
                    if len(cells)>1:
                        rows.append([cells[0],cells[-1]])
                    elif ('畸变' in line or 'distortion' in line.lower()) and ('角度' in line or '半径' in line or 'angle' in line.lower() or 'radius' in line.lower()):
                        label = re.search(r'(?:畸变|distortion).*', line, re.I)
                        rows.append(['角度（度）' if ('角度' in line or 'angle' in line.lower()) else '半径', label.group()])
                    else:
                        rows.append([line])
            tables=[('TXT',rows)]
        else:
            delimiter = '\t' if suffix == 'tsv' else ','
            tables = [('文本数据', list(csv.reader(StringIO(content), delimiter=delimiter)))]
    else:
        raise ValueError('支持 .xlsx、.xlsm、.csv、.tsv；旧版 .xls 请另存为 .xlsx。')
    choices = unit_choices or {}
    curves = []
    for sheet, rows in tables:
        position_number = position_name = ''
        wave = '未标注波长'
        header = None
        width = None
        points = []
        firstrow = lastrow = 0
        wave_at_start = wave
        prose_hints = set()

        def finish():
            nonlocal points
            if len(points) >= 3:
                fh, lh = header if header else ('第一列', '最后一列')
                kind = 'angle' if ('角' in fh or 'angle' in fh.lower()) else 'normalized'
                fields = [p[1] for p in points]
                if suffix == 'txt' and kind == 'normalized':
                    normalized_fields = _eight_column_field(text_lines, points)
                    if normalized_fields is not None:
                        fh, fields = NORMALIZED_FIELD_HEADER, normalized_fields
                if fh == NORMALIZED_FIELD_HEADER:
                    for point, field in zip(points, fields):
                        if not 0 <= field <= 1:
                            raise ValueError(f'TXT 第 {point[0]} 行的归一化视场超出 0～1，请核对第一列。')
                hints = prose_hints | distortion_unit_hints(lh)
                if any(p[3] for p in points):
                    hints.add('percent')
                unit = resolve_data_unit(hints, ('percent','fraction'), 'distortion',
                                         ('distortion', sheet, firstrow),
                                         f'{sheet} 第 {firstrow} 行起的畸变', choices)
                curves.append(Curve(str(len(curves)), filename, sheet, wave_at_start,
                                    firstrow, lastrow, fh, lh, fields,
                                    [p[2] for p in points], kind, unit,
                                    position_number=position_number, position_name=position_name))
            points = []

        for line, row in enumerate(rows, 1):
            nonempty = [i for i, v in enumerate(row) if v is not None and str(v).strip()]
            if not nonempty:
                continue
            left = row[0] if len(row) else None
            text = ' '.join(str(row[i]).strip() for i in nonempty)
            if native_fie and len(row) == 1:
                position = _CODEV_POSITION.fullmatch(text)
                if position:
                    finish()
                    position_number = position[1]
                    position_name = (position[2] or '').strip()
                    wave = '未标注波长'
                    header = width = None
                    continue
            # Only explicit unit declarations qualify as prose hints. A line
            # reporting the overall maximum need not use the same unit as the table.
            if re.match(r'^\s*(?:畸变\s*单位|units?\s+(?:of|for)\s+distortion\b|distortion\s+(?:units?\b|is\s+(?:in|expressed|given)\b))', text, re.I):
                finish()
                prose_hints = distortion_unit_hints(text)
                continue
            match = re.search(r'(?:波长|wavelength)\s*[:：]?\s*(' + NUMBER + r')\s*([^\s,，。]*)', text, re.I)
            if match:
                finish()
                unittext = match.group(2).rstrip('.').lower()
                if unittext in ('μm', 'µm', 'um', '微米', 'micron', 'microns', 'micrometer',
                                'micrometers', 'micrometre', 'micrometres'):
                    wave = wavelength_label(match.group(1), 'μm')
                elif unittext in ('nm', '纳米','nanometer','nanometers','nanometre','nanometres'):
                    wave = wavelength_label(match.group(1), 'nm')
                elif not unittext:
                    unittext = resolve_data_unit(set(), ('nm', 'μm'), 'wavelength',
                                                 ('wavelength', sheet, line), f'{sheet} 第 {line} 行波长 {match.group(1)}', choices)
                    wave = wavelength_label(match.group(1), unittext)
                else:
                    raise ValueError(f'第 {line} 行无法识别波长单位“{unittext}”，请使用 nm 或 μm。')
                continue
            # Header location is taken from the last nonempty header cell, never from
            # the intermediate numeric columns. The same column stays fixed for data.
            tail = str(row[nonempty[-1]]).strip()
            fh = str(left or '').strip()
            is_header = ('畸变' in tail or 'distortion' in tail.lower()) and len(nonempty) >= 2
            if is_header:
                finish()
                header = (fh, tail)
                width = nonempty[-1] + 1
                continue
            lastindex = width - 1 if width else nonempty[-1]
            if lastindex == 0 or lastindex >= len(row):
                continue
            rawtext = str(row[lastindex] if row[lastindex] is not None else '').strip()
            haspercent = rawtext.endswith(('%', '％'))
            try:
                x = number(left)
                y = number(rawtext.rstrip('%％'))
            except (ValueError, TypeError):
                continue
            if not points:
                wave_at_start = wave
                firstrow = line
            lastrow = line
            points.append((line, x, y, haspercent))
        finish()
    if not curves:
        raise ValueError('未找到曲线。请保留第一列角度/半径、最后一列畸变，并保留表头；每段至少需要三个有效点。')
    if suffix == 'txt':
        _txt_geometry(curves, text_lines)
    return curves


@dataclass(frozen=True)
class PreparedConsistencyCurve:
    r: np.ndarray
    distortion_pct: np.ndarray


def prepare_consistency_curve(physical, distortion_pct, focal_length, *, coordinate_type):
    """Build a radial profile. Physical coordinates and focal length use the same unit."""
    try:
        f = number(focal_length)
    except (ValueError, TypeError):
        raise ValueError('一致性计算需要有限且非零的焦距。') from None
    if not f:
        raise ValueError('一致性计算需要有限且非零的焦距。')
    points = np.asarray(physical, dtype=float)
    values = np.asarray(distortion_pct, dtype=float)
    if coordinate_type == 'radius' and points.ndim == 1:
        height = np.abs(points)
    elif coordinate_type == 'xy' and points.ndim == 2 and points.shape[1] == 2:
        height = np.hypot(points[:, 0], points[:, 1])
    else:
        raise ValueError('需要实际径向像高，或每行一对实际像面坐标 x、y。')
    if values.ndim != 1 or len(values) != len(height):
        raise ValueError('实际像高与畸变的样本数量不一致。')
    with np.errstate(over='ignore', invalid='ignore'):
        r = height / abs(f)
    return _radial_profile(r, values)


def _radial_profile(r, values):
    if not np.isfinite(r).all() or not np.isfinite(values).all():
        raise ValueError('一致性数据中的半径和畸变必须是有限数值。')
    order = np.argsort(r, kind='stable')
    radii, indices, counts = np.unique(r[order], return_index=True, return_counts=True)
    if len(radii) < 2:
        raise ValueError('每档至少需要两个不同的半径。')
    averaged = np.add.reduceat(values[order] / np.repeat(counts, counts), indices)
    return PreparedConsistencyCurve(radii, averaged)


def consistency_from_curve(curve, focal_length=None, *, coordinate_kind='reference'):
    if coordinate_kind not in ('actual', 'reference'):
        raise ValueError('请选择参考像面或实际像面。')
    physical = getattr(curve, coordinate_kind + '_xy')
    coordinate_type = 'xy'
    if physical is None:
        physical = getattr(curve, coordinate_kind + '_heights')
        coordinate_type = 'radius'
    if physical is None:
        name = '实际' if coordinate_kind == 'actual' else '参考'
        raise ValueError(f'缺少有长度单位的{name}像高或{name} X、Y 坐标。')
    if curve.unit not in ('percent', 'fraction'):
        raise ValueError('请确认原始畸变的单位。')
    values = np.asarray(curve.raw, dtype=float) * (100. if curve.unit == 'fraction' else 1.)
    return prepare_consistency_curve(physical, values,
                                     curve.distortion_focal_length if focal_length is None else focal_length,
                                     coordinate_type=coordinate_type)


def evaluate_consistency(curves):
    """Find the exact maximum spread of the piecewise-linear profiles on their shared interval."""
    curves = list(curves)
    if len(curves) < 2:
        raise ValueError('一致性对比至少需要两档数据。')
    ranges = [(float(c.r[0]), float(c.r[-1])) for c in curves]
    lo, hi = max(a for a, _ in ranges), min(b for _, b in ranges)
    if lo >= hi:
        raise ValueError('各档半径没有共同覆盖的区间。')
    nodes = np.unique(np.concatenate([c.r[(c.r >= lo) & (c.r <= hi)] for c in curves]))
    upper = np.full_like(nodes, -np.inf)
    lower = np.full_like(nodes, np.inf)
    for c in curves:
        y = np.interp(nodes, c.r, c.distortion_pct)
        np.maximum(upper, y, out=upper)
        np.minimum(lower, y, out=lower)
    with np.errstate(over='ignore', invalid='ignore'):
        spread = upper - lower
    if not np.isfinite(spread).all():
        raise ValueError('畸变差值超出可计算范围。')
    # Max-minus-min is convex between adjacent union knots. Its maximum occurs at a knot.
    pos = int(np.argmax(spread))
    r = float(nodes[pos])
    values = [float(np.interp(r, c.r, c.distortion_pct)) for c in curves]
    low_i, high_i = int(np.argmin(values)), int(np.argmax(values))
    if low_i == high_i:  # Equal profiles still refer to two distinct input datasets.
        high_i = 1 if low_i == 0 else 0
    return {'r': r, 'spread_pp': float(spread[pos]), 'min_index': low_i, 'max_index': high_i,
            'values_pct': values, 'overlap': (lo, hi), 'ranges': ranges}


def evaluate_plot_consistency(samples_by_row):
    """Compare original plotted distortions at equal displayed normalized radii."""
    curves = []
    for samples in samples_by_row:
        try:
            points = np.array([(point[0], point[1]) for point in samples], dtype=float)
        except (IndexError, TypeError, ValueError):
            raise ValueError('请提供每个绘图点的归一化半径和原始畸变。') from None
        if len(points) < 2:
            raise ValueError('每档至少需要两个不同的绘图半径。')
        rho = points[:, 0]
        if np.any((rho < 0.) | (rho > 1.)):
            raise ValueError('图上归一化半径应在 0～1 范围内。')
        curves.append(_radial_profile(rho, points[:, 1]))
    return evaluate_consistency(curves), curves


LINE_LASER_LIMIT_PX = 0.01


def evaluate_line_laser(curve, field_step=0.02, pixels_per_segment=40.0):
    """Measure raw interior samples against the chord between each pair of field boundaries."""
    step = number(field_step)
    pixels = number(pixels_per_segment)
    if not 0.0001 <= step <= 1:
        raise ValueError('分段步长应在 0.0001～1 之间，最多支持 10000 段。')
    if pixels <= 0:
        raise ValueError('每段对应的像素数应大于零。')

    field = np.asarray(curve.first, dtype=float)
    values = np.asarray(curve.raw, dtype=float)
    if field.ndim != 1 or field.shape != values.shape or not field.size:
        raise ValueError('第一列视场与最后一列畸变需要有相同数量的样本。')
    if not np.isfinite(field).all() or not np.isfinite(values).all():
        raise ValueError('视场和畸变必须是有限数值。')
    if curve.radius_kind == 'angle':
        if np.any(np.abs(field) >= 89.9):
            raise ValueError('角度应小于 89.9°，请检查第一列类型。')
        radius = np.abs(np.tan(np.deg2rad(field)))
    elif curve.radius_kind == 'normalized':
        radius = np.abs(field)
    else:
        raise ValueError('第一列类型无效。')
    if radius.max() == 0:
        raise ValueError('所有半径都为零，无法分段。')
    if curve.unit not in ('percent', 'fraction'):
        raise ValueError('请确认原始畸变的单位。')
    with np.errstate(over='ignore'):
        values_pp = values * 100 if curve.unit == 'fraction' else values
    rho = radius / radius.max()

    # Align sample coordinates that differ from a mathematical boundary only by roundoff.
    edges = np.arange(math.ceil(1 / step), dtype=float) * step
    tolerance = 8 * np.finfo(float).eps
    edges = np.append(edges[edges < 1 - tolerance], 1.)
    nearest = np.rint(rho / step) * step
    aligned = (nearest <= edges[-2]) & (np.abs(rho - nearest) <= tolerance)
    rho[aligned] = nearest[aligned]
    profile = _radial_profile(rho, values_pp)

    # A segment is measurable only if both endpoints are bracketed and it contains a raw sample.
    # searchsorted on upper edges gives interior points their segment, including the short final one.
    segment_ids = np.searchsorted(edges[1:], rho, side='left')
    lo, hi = edges[segment_ids], edges[segment_ids + 1]
    usable = (rho > lo) & (rho < hi) & (lo >= profile.r[0]) & (hi <= profile.r[-1])
    if not usable.any():
        raise ValueError('没有可评估的分段，请增加段内采样点或增大分段步长。')
    # Average coincident radii for the chord endpoints and retain every raw interior distortion.
    boundary_d = np.interp(edges, profile.r, profile.distortion_pct, left=np.nan, right=np.nan)
    ids = segment_ids[usable]
    sample_r = rho[usable]
    with np.errstate(over='ignore', invalid='ignore'):
        fraction = (sample_r - lo[usable]) / (hi[usable] - lo[usable])
        chord = (1 - fraction) * boundary_d[ids] + fraction * boundary_d[ids + 1]
        error_pp = np.abs(values_pp[usable] - chord)
        error_px = error_pp / 100 * sample_r * pixels / step
    if not np.isfinite(error_pp).all() or not np.isfinite(error_px).all():
        raise ValueError('畸变或像素误差超出可计算范围。')
    pp = int(np.argmax(error_pp))
    px = int(np.argmax(error_px))
    return {
        'max_error_pp': float(error_pp[pp]), 'max_error_px': float(error_px[px]),
        'pp_interval': (float(edges[ids[pp]]), float(edges[ids[pp] + 1])),
        'px_interval': (float(edges[ids[px]]), float(edges[ids[px] + 1])),
        'pp_rho': float(sample_r[pp]), 'px_rho': float(sample_r[px]),
        'segments': len(edges) - 1, 'sampled_segments': len(np.unique(ids)),
        'passed': bool(error_px[px] <= LINE_LASER_LIMIT_PX + 1e-14),  # Inclusive limit, with arithmetic roundoff.
    }


def fit_curve(curve, radius='auto', unit='auto', method='curve', limit=None, terms=2):
    if terms not in (2,3): raise ValueError('模型只支持两项或三项。')
    radius = curve.radius_kind if radius == 'auto' else radius
    unit = curve.unit if unit == 'auto' else unit
    x = np.asarray(curve.first, dtype=float)
    raw = np.asarray(curve.raw, dtype=float)
    if radius == 'angle':
        if np.any(np.abs(x) >= 89.9):
            raise ValueError('角度应小于 89.9°；如果第一列是半径，请切换第一列类型。')
        q = np.abs(np.tan(np.deg2rad(x)))
        definition = 'r = tan(第一列角度)，无量纲；图中纵轴另归一化为 0～1'
    elif radius == 'normalized':
        q = np.abs(x)
        definition = 'r = 第一列半径的绝对值；图中纵轴再除以最大半径'
    else:
        raise ValueError('第一列类型无效。')
    scale = float(np.max(q))
    if scale <= 0:
        raise ValueError('所有半径都为零，无法拟合。')
    rho = q / scale
    if len(np.unique(np.round(rho[rho > 0], 10))) < terms:
        raise ValueError(f'至少需要 {terms} 个不同的非零半径，才能确定模型系数。')
    d = raw / 100 if unit == 'percent' else raw
    # Solve on scaled radius for conditioning; return coefficients on stated r.
    A = np.column_stack([rho**(2*(i+1)) for i in range(terms)])
    if method == 'curve':
        lhs, rhs = A, d
    elif method == 'point':
        lhs, rhs = A * rho[:, None], d * rho
    else:
        raise ValueError('拟合方法无效。')
    c, _, rank, _ = np.linalg.lstsq(lhs, rhs, rcond=None)
    if rank != terms:
        raise ValueError('数据不足以稳定确定模型系数，请增加不同半径的数据点。')
    pred = A @ c
    error = (pred - d) * 100
    dpp = d * 100
    dmax = float(np.max(np.abs(dpp)))
    worst = int(np.argmax(np.abs(error)))
    maxerr = float(np.max(np.abs(error)))
    relative = 100 * maxerr / dmax if dmax > 1e-14 else None
    if limit is not None and (not math.isfinite(limit) or limit < 0):
        raise ValueError('允许偏差应为大于或等于零的有限数值。')
    verdict = '未设置允许偏差'
    if limit is not None:
        passed = maxerr <= (dmax * limit / 100) + 1e-12
        verdict = '满足所设偏差' if passed else '超过所设偏差'
    order = np.argsort(rho, kind='stable')
    t = np.linspace(0, 1, 601)
    dense = 100 * sum(c[i]*t**(2*(i+1)) for i in range(terms))
    central = (rho <= .100001) & (rho > 0)
    return {
        'source': curve.info(), 'unit': unit, 'radius': radius,
        'definition': definition, 'method': method,
        'coefficients': [float(c[i]/scale**(2*(i+1))) for i in range(terms)],
        'terms': terms,
        'coefficients_normalized': c.tolist(), 'radius_max': scale,
        'distortion_unit': 'D 为小数比例，例如 0.005 代表 0.5%',
        'n': len(d), 'dmax': dmax, 'max_error': maxerr,
        'rms_error': float(np.sqrt(np.mean(error**2))),
        'relative_error': relative, 'worst_radius': float(rho[worst]),
        'worst_distortion': float(dpp[worst]), 'worst_fit': float(pred[worst]*100),
        'point_error': float(np.max(np.abs((pred-d)*q))),
        'limit': limit, 'verdict': verdict,
        'center_count': int(np.count_nonzero(central)),
        'sample_min_radius': float(np.min(rho[rho>0])),
        'samples': [[float(rho[i]), float(dpp[i]), float(pred[i]*100), float(error[i]), float(x[i])] for i in order],
        'fit': [[float(a), float(b)] for a, b in zip(t, dense)],
    }
