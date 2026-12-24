"""Field dictionary, controlled vocabulary and spreadsheet imports."""
import csv
import json
import re
import subprocess
import tempfile
from pathlib import Path
from openpyxl import load_workbook
from parameters import SHUTTER, INTERFACE_NAMES, unit_for
from common import DB, TYPES, ident, csv_rows

def spreadsheet_labels(source, command):
    labels, aliases = {}, []
    with tempfile.TemporaryDirectory(prefix='vision-xls-') as temp:
        files = [source / '产品csv/AI数据库表、字段定义.xls', source / '简称术语.xls']
        subprocess.run([command, f'-env:UserInstallation=file://{temp}/profile', '--headless',
                        '--convert-to', 'xlsx', '--outdir', temp, *map(str, files)],
                       check=True, capture_output=True, text=True)
        book = load_workbook(Path(temp) / (files[0].stem + '.xlsx'), read_only=True, data_only=True)
        for sheet in book:
            if '弃' in sheet.title:
                continue
            table_names = {}
            for row in sheet.values:
                for start in range(0, len(row) - 3, 5):
                    table, _, key, label = row[start:start+4]
                    if isinstance(table, str) and re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]*', table.strip()):
                        table_names[start] = table.strip().lower().replace('bowllight', 'bowlight')
                    if isinstance(key, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', key.strip()) and label:
                        labels.setdefault((table_names.get(start), key.strip().lower()), str(label).strip())
        book.close()
        terms = load_workbook(Path(temp) / (files[1].stem + '.xlsx'), read_only=True, data_only=True)
        for row in list(terms.worksheets[0].values)[1:]:
            term, alternate = row[5:7]
            if term and alternate:
                aliases.extend((term, v.strip()) for v in re.split('[、；]', alternate) if v.strip())
        terms.close()
    return labels, aliases


class Catalogs:
    def catalogs(self, labels, source_aliases):
        for table in ('brand', 'category'):
            for row in csv_rows(DB / f'reference/{table}.csv'):
                self.add(table, **row)
        self.categories = {r['category_id']: r for r in self.rows['category']}
        self.brands = {}
        brand_extra = {
            'hikvision': '海康|hik', 'dahua': '大华华睿|华睿', 'mechmind': '梅卡|Mech Mind|Mech-Mind',
            'basler': 'Balser', 'sszn': '深视智能', 'daheng': '大恒图像', 'raythink': '艾睿光电|睿创燧石|燧石',
            'ordovision': '奥陶纪光电|OTJ', 'coolens': '视清科技', 'canrill': '灿锐光学|CR',
            'vlight': '纬朗光电|V-Light',
        }
        evidence = '简称术语.xls；补充资料/简称术语对照表_明文补充版.md §一；reference/brand.csv'
        for row in self.rows['brand']:
            bid, zh, en = (row[k] for k in ('brand_id', 'name_zh', 'name_en'))
            for alias in [zh, en, zh+'/'+en, *brand_extra.get(bid, '').split('|')]:
                if alias:
                    self.brands[alias.casefold()] = bid
                    self.alias('brand', alias, zh+'/'+en, evidence, brand_id=bid)
        self.alias('category', 'bowllight', 'bowlight', '产品csv/bowlight.csv → _尺寸图/light/bowllight', category_id='bowlight')
        for raw, target in {**INTERFACE_NAMES, **SHUTTER}.items():
            if raw != target:
                self.alias('interface' if raw in INTERFACE_NAMES else 'enum', raw, target,
                           '补充资料/简称术语对照表_明文补充版.md；产品CSV接口与快门列')
        for term, alias in source_aliases:
            if alias != term and '也常称为' not in alias:
                self.alias('term', alias, term, '简称术语.xls / Sheet1')
        terms_path = self.source / '补充资料/简称术语对照表_明文补充版.md'
        for line in terms_path.read_text().split('## 二、')[1].split('## 三、')[0].splitlines():
            parts = [part.strip() for part in line.strip('|').split('|')]
            if len(parts) != 2 or parts[0] in {'标准术语', '---', 'hik、hikvision', '大华华睿',
                                               'Mech Mind、Mech-Mind', 'SSZN', 'DaHeng', 'OTJ',
                                               'Coolens', 'CR、canrill', 'V-Light', '睿创燧石、燧石'}:
                continue
            if line.startswith('|') and not re.search(r'\(.*错误|参数库拼写|公式|能力比|\d[/~]|÷', parts[1]):
                for term in re.split('[、；]', parts[1]):
                    if term.strip() and term.strip() != parts[0]:
                        self.alias('term', term.strip(), parts[0], '补充资料/简称术语对照表_明文补充版.md §二')

        self._load_mapping(labels)

    def _load_mapping(self, labels):
        self.mapping = {}
        for row in csv_rows(DB / 'reference/source_mapping_517.csv'):
            table, field = row['source_table'], row['source_field']
            targets = json.loads(row['suggested_targets'])
            extra = {
                ('lightcontroller', 'suitablelight'): ['spec_controller.suitable_light'],
                ('linescancontroller', 'suitablelight'): ['spec_controller.suitable_light'],
                ('lightcontroller', 'triggermode'): ['spec_controller.external_trigger'],
                ('linescancontroller', 'triggermode'): ['spec_controller.external_trigger'],
                ('threelinescancamera', 'lasertype'): ['spec_camera3d.wavelength_nm'],
                ('threestructuredcamera', 'lasertype'): ['spec_camera3d.wavelength_nm'],
            }
            targets.extend(extra.get((table, field), []))
            units = sorted({u for k in targets if (u := unit_for(k)) and TYPES.get(k) in ('pos', 'amount', 'numeric', 'integer')})
            self.mapping[table, field] = self.add(
                'field_dictionary', source_table=table, source_field=field, category_id=table,
                label_zh={
                    ('threelinescancamera', 'resolutionlength'): 'X 轴分辨率（长度量）',
                    ('threelinescancamera', 'resolutionheight'): 'Y 轴分辨率（长度量，来源为空）',
                    ('codereader', 'sensorsize'): '像元（原定义表，暂无读码器像元专用列）',
                }.get((table, field), labels.get((table, field.casefold()), field)), targets=targets,
                data_type=' / '.join(sorted({TYPES.get(k, 'reference') for k in targets})),
                unit=' / '.join(units) or None, parse_rule=row['note'] + '。按源表处理，缺失、异常和无专用列保留逐字段原文。',
                nonempty_count=0, issue_count=0)

    def alias(self, kind, raw, canonical, evidence, **keys):
        aid = ident('al', kind, raw, canonical)
        if not any(row['alias_id'] == aid for row in self.rows['alias']):
            self.add('alias', alias_id=aid, kind=kind, alias_text=raw, canonical_text=canonical,
                     evidence=evidence, **keys)
