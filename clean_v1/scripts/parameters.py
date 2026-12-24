"""Conservative, table-aware conversion of source parameter values."""
import re
from decimal import Decimal

NUM = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)'
FACTORS = {
    'mm': {'mm': 1, 'um': '.001', 'cm': 10, 'm': 1000},
    'μm': {'um': 1, 'mm': 1000}, 'nm': {'nm': 1, 'um': 1000},
    'μs': {'us': 1, 'ns': '.001', 'ms': 1000, 's': 1000000},
    'Hz': {'hz': 1, 'khz': 1000, 'lps': 1, '行/s': 1},
    'fps': {'fps': 1, '帧/s': 1}, 'g': {'g': 1, 'kg': 1000},
    'W': {'w': 1, 'mw': '.001'}, 'V': {'v': 1, 'vdc': 1, 'vac': 1},
    'A': {'a': 1, 'ma': '.001'}, '°C': {'°c': 1}, '°': {'°': 1, 'deg': 1},
    'MP': {'mp': 1, 'm': 1}, 'lp/mm': {'lp/mm': 1, 'lpmm': 1},
    'Mbps': {'mbps': 1, 'gbps': 1000, 'mb/s': 8, 'gb/s': 8000},
    'px': {'px': 1, 'pixel': 1}, 'bit': {'bit': 1, 'bits': 1},
    'mm/s': {'mm/s': 1, 'm/s': 1000}, '次/s': {'次/s': 1, 'reads/s': 1},
    '路': {'路': 1, '通道': 1}, '%': {'%': 1}, '×': {'×': 1, 'x': 1}, 'F': {},
}
SUFFIX = {'px': 'px', 'mm': 'mm', 'um': 'μm', 'nm': 'nm', 'us': 'μs', 'hz': 'Hz',
          'w': 'W', 'v': 'V', 'a': 'A', 'deg': '°', 'mp': 'MP', 'pct': '%', 'g': 'g',
          'fps': 'fps', 'c': '°C', 'mbps': 'Mbps'}
INTERFACE_FIELDS = {'lensinterface': 'mount', 'threadedinterface': 'thread',
                    'datainterface': 'data', 'powerinterface': 'power',
                    'controlinterface': 'control', 'lightoutputinterface': 'light'}
INTERFACE_NAMES = {
    'usc3.0': 'USB3.0', 'usb3.0': 'USB3.0', 'usb2.0': 'USB2.0',
    'cameralink': 'Camera Link', 'coaxpress': 'CoaXPress', 'cxp-12': 'CXP-12',
    'gige': 'GigE', '5gige': '5GigE', '10gige': '10GigE',
    '千兆以太网': 'GigE', '百兆以太网': 'Fast Ethernet',
    'gigabitethernet': 'GigE', 'fastethernet': 'Fast Ethernet',
    'rs232': 'RS-232', 'rs485': 'RS-485', 'rs422': 'RS-422', 'poe': 'PoE',
}
SHUTTER = {'roling': 'Rolling', 'rolling': 'Rolling', 'globa': 'Global',
           'giobal': 'Global', 'gobal': 'Global', 'global': 'Global'}
EMPTY = {'', '—', '–', '-', '/', 'n/a', 'nan', 'null', '暂无', '未知'}
VARIANT_FIELDS = ('lensinterface', 'interface', 'datainterface', 'color', 'focallength',
                  'magnification', 'resolutionlength', 'resolutionheight', 'common',
                  'focusmethod', 'terminal', 'connector')


def unit_for(key):
    field = key.split('.')[-1]
    special = {'aperture_min': 'F', 'aperture_max': 'F', 'channels': '路',
               'bit_depth': 'bit', 'reads_per_s': '次/s', 'move_mm_s': 'mm/s',
               'magnification_min': '×', 'magnification_max': '×', 'resolution_lp_mm': 'lp/mm'}
    return special.get(field, SUFFIX.get(field.rsplit('_', 1)[-1]))


def interfaces(value, kind):
    if kind in {'data', 'mount'}:
        parts = re.split(r'[,;、]|(?<!\d)/+|/(?=[A-Z])', value)
    else:
        parts = re.split(r'[,;、](?![^()]*\))', value)
    result = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        plain = re.sub(r'\(.*\)$', '', part).strip()
        lookup = re.sub(r'\s+', '', plain).lower()
        if kind == 'mount':
            code = re.sub(r'\(FBL[\d.]+\)$', '', part, flags=re.I).strip().upper()
        elif kind == 'data':
            code = INTERFACE_NAMES.get(lookup, part)
        else:
            code = part
        if code and code not in result:
            result.append(code)
    return result


def numeric(value, unit, default_scale=1):
    text = value.lower().replace('μ', 'u').replace('µ', 'u').replace('−', '-')
    text = text.replace('≤', '<=').replace('≥', '>=').replace('℃', '°c')
    text = re.sub(r'\s+', '', text)
    factors = FACTORS.get(unit, {})
    suffix = '|'.join(re.escape(k) for k in sorted(factors, key=len, reverse=True))
    token = rf'({NUM})({suffix})?' if suffix else rf'({NUM})()'
    if unit == 'F':
        text = re.sub(r'f(?=\d)', '', text)
    if unit == 'V':
        text = re.sub(r'^(ac|dc)', '', text)
    match = re.fullmatch(rf'(<=|>=|<|>|=)?{token}(?:[-~～–—至]{token})?', text)
    if not match:
        return None
    op, a, au, b, bu = match.groups()
    if op and b:
        return None
    def scaled(number, explicit):
        return Decimal(number) * Decimal(str(factors[explicit] if explicit else default_scale))
    low = scaled(a, au or bu)
    if b is not None:
        high = scaled(b, bu or au)
        if low > high:
            return None
        return low, high, 'range'
    return low, None, op or '='


def convert(table, family, field, value, targets, types):
    """Return normalized outputs, status, reason, and independently traceable conditions."""
    conditions = {}
    output = {}
    if value.casefold() in EMPTY:
        return output, 'missing', '源值为空或缺失标记', conditions
    if ((table, field, value) in {
        ('telecentriclens', 'dof', '45410'), ('codereader', 'fov', '88*66-145*1092'),
        ('codereader', 'fov', '53*39-96*725'), ('normallens', 'sensorsize', '1.8″')
    } or table == 'smartcamera' and field in {'cpu', 'algorithm'}
        or table == 'codereader' and field == 'sensorsize'):
        return output, 'suspect', '疑似录入错误或来源列语义错位，需比对厂商资料', conditions
    spec_targets = [k for k in targets if k in types and k != 'spec_common.extra']
    if field in INTERFACE_FIELDS or field == 'interface':
        kind = INTERFACE_FIELDS.get(field, 'mount' if family == 'lens' else 'light')
        codes = interfaces(value, kind)
        if codes:
            output['variant_interface.interface_code'] = (codes, None, None, None, 'in')
            conditions['kind'] = kind
    elif field == 'power':
        _parse_supply(value, output, conditions)
    elif field in {'zaccuracy', 'vdivde'} and '@' in value:
        a, b = value.split('@', 1)
        quantity, distance = numeric(a, 'mm'), numeric(b, 'mm')
        if quantity and distance and quantity[2] == distance[2] == '=':
            conditions.update(test_distance_mm=str(distance[0]), candidate_measurement_mm=str(quantity[0]))
        return output, 'suspect', '有测试条件，指标定义与测试距离待审核', conditions
    elif field in {'resolutionrgb', 'resolutiondepth', 'nearfov', 'middlefov', 'farfov', 'fov'}:
        pair = re.fullmatch(rf'\s*({NUM})\s*[x×*]\s*({NUM})\s*(?:mm|px)?', value, re.I)
        double = re.fullmatch(rf'({NUM})\s*[x×*]\s*({NUM})\s*[-~]\s*({NUM})\s*[x×*]\s*({NUM})', value)
        if field.startswith('resolution') or (family == 'camera3d' and field != 'fov'):
            measures = pair.groups() if pair else ()
            if not measures and table == 'threelinescancamera':
                width = numeric(value, 'mm')
                if width and width[2] == '=':
                    measures = (width[0],)
            for target, measure in zip(spec_targets, measures):
                output[target] = (None, Decimal(measure), None, None, '=')
        if not output:
            if pair or double:
                conditions['ordered_source_axes'] = list((double or pair).groups())
            return output, 'suspect', '视场轴、单位或对应工作距离需复核' if field.endswith('fov') else '存在多组分辨率或格式需要核实', conditions
    elif spec_targets:
        _parse_targets(table, field, value, spec_targets, types, output, conditions)
    else:
        return output, 'raw_only', '契约无专用列，随原记录及扩展字段保留', conditions
    if not output:
        return output, 'suspect', '数值、量纲、轴向或取值语义未通过保守解析', conditions
    return output, 'ok', None, conditions


def _parse_supply(value, output, conditions):
    output['spec_common.supply_text'] = (value, None, None, None, None)
    plain = numeric(value, 'W')
    if plain:
        a, b, op = plain
        output['spec_common.power_w'] = (None, a, None, b, op)
    else:
        match = re.fullmatch(rf'\s*({NUM}\s*(?:VDC|W|A|V))\s*[/@]\s*({NUM}\s*(?:VDC|W|A|V))\s*', value, re.I)
        if match:
            for token in match.groups():
                for unit, key in [('W', 'power_w'), ('A', 'current_a'), ('V', 'voltage_v')]:
                    quantity = numeric(token, unit)
                    if quantity and re.search(r'[a-z]', token, re.I):
                        output['spec_common.' + key] = (None, quantity[0], None, None, '=')
        else:
            voltage = numeric(value, 'V')
            if voltage and re.search(r'v', value, re.I):
                a, b, op = voltage
                output['spec_common.voltage_v'] = (None, a, None, b, op)
            if re.search(r'poe|以太网供电', value, re.I):
                conditions['poe'] = True
    if len(output) == 1:
        conditions['supply_only_or_complex'] = True


def _parse_targets(table, field, value, spec_targets, types, output, conditions):
    for target in spec_targets:
        typ = types[target]
        if target.endswith('delay_op'):
            continue
        if typ == 'boolean':
            positive = {'中孔', '平行', '有', '是', 'true', '1'}
            negative = {'无', '否', '非平行', 'false', '0'}
            if value.casefold() in positive | negative:
                output[target] = (value.casefold() in positive, None, None, None, None)
        elif typ == 'jsonb' and field == 'barcodetype':
            output[target] = ([s.strip() for s in re.split(r'[;、,](?![^()]*\))', value) if s.strip()], None, None, None, 'in')
        elif typ == 'text':
            v = SHUTTER.get(value.casefold(), value) if field == 'shuttertype' else value
            if target.endswith('sensor_format'):
                v = re.sub(r'["”″]', '″', v)
            if field == 'color':
                v = re.sub(r'^IR(?=\d)', '红外', v, flags=re.I)
            if field == 'iplevel':
                v = re.sub(r'^ip', 'IP', v, flags=re.I)
            output[target] = (v, None, None, None, None)
        else:
            _quantity(table, field, value, target, typ, output, conditions)


def _quantity(table, field, value, target, typ, output, conditions):
    unit = unit_for(target)
    val = value
    scale = 1000000 if field == 'collecttime' else 1
    if field == 'weight':
        if table == 'linescanlens' and re.fullmatch(NUM, val) and Decimal(val) < 10:
            return
        if val.startswith('约'):
            conditions['approximate'] = True
            val = val[1:].strip()
    if field == 'fps' and table == 'infraredtemperaturecamera':
        val = re.sub(r'hz$', 'fps', val, flags=re.I)
    if field == 'resolution' and not re.search(r'mp?$' if unit == 'MP' else r'lp/?mm$', val, re.I):
        return
    if field == 'aperture' and val.endswith('-C'):
        if target.endswith('_max'):
            return
        val = val[:-2]
        conditions['closed_end'] = 'C'
    if field == 'powerinvoltage':
        val = re.sub(r'[, ]*\b50\s*/\s*60\s*hz$', '', val, flags=re.I)
        if val != value:
            conditions['input_frequency_hz'] = [50, 60]
    if field == 'worktemperature' and val.startswith('工作温度'):
        val = re.split(r'[,，]', val, maxsplit=1)[0].removeprefix('工作温度').strip()
        conditions['source_scope'] = '工作温度'
    if field in {'powerout', 'poweroutcurrent', 'singlepoweroutcurrent'}:
        if re.search(r'\bmax$', val, re.I):
            val = re.sub(r'\s*max$', '', val, flags=re.I)
            conditions['rated_maximum'] = True
        val = re.sub(r'\s*\(单通道\)$', '', val)
    parsed = numeric(val, unit, scale)
    if not parsed:
        return
    a, b, op = parsed
    if typ == 'integer' and a != a.to_integral_value():
        return
    if target.endswith('delay_us'):
        if b is None:
            output['spec_controller.delay_op'] = (op, None, None, None, None)
    output[target] = (None, a, None, b, op)
