"""Build the 33 PostgreSQL import files and private quality inventories."""
import csv
import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from common import DB, CONTRACT, TYPES, VERSION, dump, ident, sha, norm, raw_text
from catalogs import Catalogs
from parameters import convert, unit_for, VARIANT_FIELDS, EMPTY

class Batch(Catalogs):
    def __init__(self, source, output, rules):
        self.case_rules = rules
        self.source = source
        self.output = output
        self.rows = {k: [] for k in CONTRACT}
        self.issue_keys = set()
        self.files = {p.relative_to(source).as_posix(): sha(p) for p in sorted(source.rglob('*'))
                      if p.is_file() and p.name != '.DS_Store'}
        manifest = hashlib.sha256(dump(self.files).encode()).hexdigest()
        self.batch = ident('b', VERSION, manifest, rules)
        self.add('import_batch', batch_id=self.batch, source_version='视觉小百科第三方资料',
                 pipeline_version=VERSION, manifest_sha256=manifest, note='原件相对资料根目录，待业务审核')
        self.stats = defaultdict(Counter)
        self.variants = {}
        self.products = {}
        self.models = defaultdict(list)
        self.image_refs = []
        self.page_review = []
        self.external = []
        self.media_refs = []
        self.relations_summary = Counter()

    def add(self, table, **row):
        if row.keys() - CONTRACT[table]['columns'].keys():
            raise ValueError((table, row.keys() - CONTRACT[table]['columns'].keys()))
        self.rows[table].append(row)
        return row

    def issue(self, path, locator, reason, *, variant=None, field=None, raw=None,
              kind='review', severity='warning', impact='该值或关联需要复核',
              action='对照原件或厂商规格确认', owner='数据治理/业务'):
        issue_key = ident('i', self.batch, path, locator, field, kind, reason, raw, variant)
        if issue_key in self.issue_keys:
            return
        self.issue_keys.add(issue_key)
        self.add('data_issue', issue_id=issue_key,
                 batch_id=self.batch, source_path=path, locator=locator, variant_id=variant,
                 source_field=field, raw_value=raw_text(raw) if raw is not None else None,
                 issue_type=kind, severity=severity, reason=reason, impact=impact,
                 suggested_action=action, owner_ref=owner, status='open')

    def specifications(self):
        field_sets = defaultdict(set)
        enums = defaultdict(set)
        for path in sorted((self.source / '产品csv').glob('*.csv')):
            self._read_table(path, field_sets, enums)
        if set(self.mapping) != {(t, f) for t, fields in field_sets.items() for f in fields}:
            raise ValueError('实测列与参考映射不一致')
        for key, row in self.mapping.items():
            if 0 < len(enums[key]) <= 30 and key[1] in {
                'color', 'brand', 'shuttertype', 'lensinterface', 'interface', 'parallel',
                'hole', 'triggermode', 'drivemode', 'controllertype', 'imageprinciple', 'sensortype',
            }:
                row['enum_values'] = sorted(enums[key])
            if row['nonempty_count'] == 0:
                self.issue(f'产品csv/{key[0]}.csv', '整列', '来源整列为空', field=key[1], kind='empty_column',
                           impact='该来源无该项参数或资料引用', action='向资料方核实适用性并补录')

    def _read_table(self, path, field_sets, enums):
        source_path = path.relative_to(self.source).as_posix()
        table = path.stem
        family = self.categories[table]['family']
        records = []
        with path.open(encoding='utf-8-sig', newline='') as file:
            reader = csv.DictReader(file, strict=True)
            field_sets[table].update(reader.fieldnames)
            while True:
                line = reader.line_num + 1
                try:
                    row = next(reader)
                except StopIteration:
                    break
                if None in row or None in row.values():
                    raise ValueError((source_path, line, 'CSV 列数错误'))
                records.append((line, row))
        groups = defaultdict(set)
        prepared = []
        for line, row in records:
            values = {k: norm(v) for k, v in row.items()}
            # Keep exact case, punctuation and full-width model characters in the identity.
            model = row['productmodel'].strip()
            if not model or not row['brand'].strip():
                raise ValueError((source_path, line, '产品或品牌缺失'))
            brand = self.brands.get(values['brand'].casefold()) or self.brands[values['brand'].split('/')[0].casefold()]
            pid = ident('p', table, brand, model)
            attrs = {k: values[k] for k in VARIANT_FIELDS if values.get(k, '').casefold() not in EMPTY}
            core = {k: v for k, v in values.items() if k not in {'brand', 'productmodel', 'dimension',
                    'filelink', 'manuallink', 'iodrawing', 'electricaldiagram'}}
            signature = ident('sv', core)
            groups[pid, dump(attrs)].add(signature)
            prepared.append((line, row, values, model, brand, pid, attrs, signature))

        self._map_records(table, family, source_path, prepared, groups, enums)

    def _map_records(self, table, family, source_path, prepared, groups, enums):
        stats = self.stats[table]
        seen = set()
        for number, (line, row, values, model, brand, pid, attrs, signature) in enumerate(prepared, 1):
            stats['input'] += 1
            locator = f'记录 {number} / 物理行 {line}'
            conflict = len(groups[pid, dump(attrs)]) > 1
            duplicate = dump(row) in seen
            seen.add(dump(row))
            variant_key = ident('attrs', attrs) if attrs else 'base'
            if conflict:
                variant_key += ':' + signature
            vid = ident('v', pid, variant_key)
            if pid not in self.products:
                kind = 'series' if re.search(r'(?i)(?:^|[-_])(?:xx+|yy+)(?:[-_]|$)|系列|\*', model) else (
                    'combined' if '/' in model else 'exact')
                product = self.add('product', product_id=pid, category_id=table, family=family,
                                   brand_id=brand, model_raw=model, model_search=norm(model).casefold(),
                                   model_kind=kind)
                self.products[pid] = product
                self.models[product['model_search']].append(product)
                stats['products'] += 1
            first = vid not in self.variants
            if first:
                self.add('variant', variant_id=vid, product_id=pid, family=family, variant_key=variant_key,
                         attributes=attrs, status='pending', is_orderable=False, batch_id=self.batch)
                self.variants[vid] = (pid, row, source_path, locator)
                stats['variants'] += 1
            nonexact = self.products[pid]['model_kind'] != 'exact' or values.get('common') == '定制'
            if duplicate:
                disposition, reason = 'duplicate', '全字段与较早源记录相同'
            elif conflict or nonexact:
                disposition, reason = 'review', '同规格键参数冲突' if conflict else '组合、系列或定制采购范围需确认'
            else:
                disposition, reason = 'mapped', None
            stats[disposition] += 1
            stats['conflict'] += conflict
            self.add('source_row', batch_id=self.batch, source_table=table, source_path=source_path,
                     file_sha256=self.files[source_path], record_no=number, physical_line=line,
                     raw_data={k: raw_text(v) for k, v in row.items()}, disposition=disposition,
                     variant_id=vid, reason=reason)
            if disposition == 'review':
                self.issue(source_path, locator, reason, variant=vid, field='productmodel', raw=row['productmodel'],
                           kind='variant_conflict' if conflict else 'model_scope', impact='待审核规格')
            self.image_refs.append((vid, source_path, locator, row.get('dimension', ''), model))
            self.spec_row(table, family, number, row, values, vid, first, conflict, source_path, locator, enums)

    def spec_row(self, table, family, number, raw, values, vid, first, conflict, path, locator, enums):
        candidates = defaultdict(list)
        field_results = {}
        for field, value in values.items():
            dictionary = self.mapping[table, field]
            dictionary['nonempty_count'] += bool(raw[field].strip())
            if value.casefold() not in EMPTY:
                enums[table, field].add(value)
            targets = dictionary['targets']
            if field in {'brand', 'productmodel', 'dimension'} and value.casefold() not in EMPTY:
                key = targets[0]
                decoded = {key: (raw[field].strip() if field == 'productmodel' else value, None, None, None, None)}
                status, reason, evidence = 'ok', None, {}
            else:
                decoded, status, reason, evidence = convert(table, family, field, value, targets, TYPES)
            if status == 'ok':
                if field == 'triggermode' and family == 'controller' and '支持外触发' in value:
                    decoded['spec_controller.external_trigger'] = (True, None, None, None, None)
                if field == 'lasertype' and family == 'camera3d':
                    wave = re.findall(r'([\d.]+)\s*nm', value, flags=re.I)
                    if len(wave) == 1 and '/' not in value:
                        from decimal import Decimal
                        decoded['spec_camera3d.wavelength_nm'] = (None, Decimal(wave[0]), None, None, '=')
                if field == 'powerout' and re.search(r'单通道', value):
                    decoded = {}
                    status, reason = 'suspect', '功率来源标注为单通道，不能进入总功率列'
            field_results[field] = (decoded, status, reason, evidence)
            for key, (norm_value, a, _, b, op) in decoded.items():
                if key not in TYPES or key == 'variant_interface.interface_code':
                    continue
                typ = TYPES[key]
                if key.endswith('.extra'):
                    continue
                if a is None:
                    result = norm_value
                elif op == 'range':
                    result = a if '_min_' in key else b if '_max_' in key else None
                elif op in ('<', '<=') and '_max_' in key or op in ('>', '>=') and '_min_' in key:
                    result = a
                elif op == '=' or key.endswith('.delay_us'):
                    result = a
                else:
                    result = None
                if a is not None and (typ in {'pos', 'integer'} and a <= 0 or typ == 'amount' and a < 0):
                    field_results[field] = ({}, 'suspect', '违反目标列数值取值约束', evidence)
                    break
                if result is not None:
                    candidates[key].append((field, result))

        chosen, blocked = self._resolve(candidates, field_results)
        self._save_values(table, family, number, raw, vid, first, conflict, path, locator,
                          field_results, chosen, blocked)

    @staticmethod
    def _resolve(candidates, field_results):
        chosen = {}
        blocked = {}
        for key, choices in candidates.items():
            eligible = [(f, v) for f, v in choices if field_results[f][1] == 'ok']
            if not eligible:
                continue
            if key == 'spec_lens.wd_min_mm' and any(f == 'workdistance' for f, _ in eligible):
                eligible = [(f, v) for f, v in eligible if f == 'workdistance']
            if len({repr(v) for _, v in eligible}) > 1:
                blocked.update({f: f'多个源列对 {key} 给出不一致值' for f, _ in eligible})
            else:
                chosen[key] = eligible[0]
        pairs = [
            ('spec_common', 'temperature_min_c', 'temperature_max_c'),
            ('spec_light', 'inner_radius_mm', 'outer_radius_mm'),
            ('spec_light', 'inner_diameter_mm', 'outer_diameter_mm'),
            ('spec_light', 'has_hole', 'is_parallel'),
            ('spec_lens', 'wd_min_mm', 'wd_max_mm'),
        ]
        for spec, low, high in pairs:
            a, b = chosen.get(f'{spec}.{low}'), chosen.get(f'{spec}.{high}')
            if a and b and (a[1] and b[1] if low == 'has_hole' else a[1] > b[1]):
                blocked.update({a[0]: f'{low} 与 {high} 相互冲突', b[0]: f'{low} 与 {high} 相互冲突'})

        return chosen, blocked

    def _save_values(self, table, family, number, raw, vid, first, conflict, path, locator,
                     field_results, chosen, blocked):
        for field, (decoded, status, reason, evidence) in field_results.items():
            if field in blocked:
                decoded, status, reason = {}, 'conflict', blocked[field]
            if status in {'suspect', 'conflict'}:
                self.mapping[table, field]['issue_count'] += 1
                self.stats[table]['suspect_fields'] += 1
                self.issue(path, locator, reason, variant=vid, field=field, raw=raw[field], kind=status,
                           impact='暂不进入类型化筛选')
            if status == 'missing':
                self.stats[table]['missing_fields'] += 1
            if first and 'variant_interface.interface_code' in decoded:
                codes = decoded['variant_interface.interface_code'][0]
                for code in codes:
                    self.add('variant_interface', variant_id=vid, kind=evidence['kind'], interface_code=code,
                             details={'source_field': field, 'raw': raw[field]})
            for key in list(dict.fromkeys([*self.mapping[table, field]['targets'], *decoded])):
                n, a, lo, hi, op = decoded.get(key, (None, None, None, None, None))
                entry_status, entry_reason = status, reason
                if key not in decoded and status == 'ok':
                    entry_status, entry_reason = 'raw_only', '无独立来源值或由该来源在关系表另行处理'
                if key in decoded and op == 'range':
                    a, lo = None, a
                conditions = dict(evidence)
                if key in chosen and chosen[key][0] != field:
                    conditions['typed_source_preference'] = chosen[key][0]
                if conflict and entry_status == 'ok' and key.startswith('spec_'):
                    conditions['variant_conflict_pending'] = True
                self.add('spec_value', batch_id=self.batch, source_table=table, record_no=number,
                         source_field=field, target_key=key, raw_value=raw_text(raw[field]), normalized=n,
                         value_num=None if a is None else str(a), min_num=None if lo is None else str(lo),
                         max_num=None if hi is None else str(hi), comparator=op,
                         unit=unit_for(key) if TYPES.get(key) in {'pos','amount','numeric','integer'} else None,
                         conditions=conditions or None, status=entry_status, reason=entry_reason)
        if first:
            typed = defaultdict(dict)
            for key, (field, val) in chosen.items():
                if field not in blocked and field_results[field][1] == 'ok':
                    target, column = key.split('.')
                    typed[target][column] = val
            common = typed['spec_common']
            common['extra'] = {f: raw_text(v) for f, v in raw.items()
                               if v and f not in {'brand', 'productmodel'} and
                               (not field_results[f][0] or f in blocked)}
            self.add('spec_common', variant_id=vid, **common)
            self.add('spec_' + family, variant_id=vid, **typed['spec_' + family])

    def write(self):
        report = self.output / 'report'
        report.mkdir(exist_ok=True)
        for name, spec in CONTRACT.items():
            path = self.output / f'{name}.{spec["format"]}'
            header = list(spec['columns'])
            template = DB / 'templates' / path.name
            rows = self.rows[name]
            keys = [tuple(r[k] for k in spec['pk']) for r in rows]
            if len(keys) != len(set(keys)):
                raise ValueError((name, Counter(keys).most_common(3), '重复主键'))
            if not rows:
                shutil.copyfile(template, path)
                continue
            with path.open('w', encoding='utf-8', newline='') as file:
                if spec['format'] == 'csv':
                    assert next(csv.reader(template.open(encoding='utf-8-sig'))) == header
                    writer = csv.DictWriter(file, header)
                    writer.writeheader()
                    for row in rows:
                        writer.writerow({k: dump(v) if isinstance(v, (dict, list, bool)) else v for k, v in row.items()})
                else:
                    for row in rows:
                        # The loader accepts object/array payloads or JSON text for JSONB.
                        # Quote JSON string scalars so its json.loads keeps their string type.
                        file.write(dump({k: dump(v) if isinstance(v, str) and spec['columns'][k] == 'jsonb' else v
                                         for k, v in row.items() if v is not None}) + '\n')
        (report / '来源哈希.json').write_text(json.dumps(self.files, ensure_ascii=False, indent=2) + '\n')
        export_csv(report / 'PDF逐页复核.csv', self.page_review, ('source_path','page','text_chars','status'))
        export_csv(report / '受限外链定位.csv', self.external, ('source_path','locator','original_url','asset_id'))
        export_csv(report / '文档图片来源.csv', self.media_refs, ('source_path','locator','asset_id','relationship'))
        export_csv(report / '逐表清洗统计.csv', [dict(source_table=k, **v) for k, v in sorted(self.stats.items())],
                   ('source_table','input','products','variants','mapped','duplicate','review','quarantined',
                    'conflict','missing_fields','suspect_fields','missing_drawing','casefold_drawing'))
        summary = {'tables': {k: len(v) for k, v in self.rows.items()},
                   'issues': dict(Counter(r['issue_type'] for r in self.rows['data_issue'])),
                   'assets': dict(Counter((r['purpose']+' / '+r['quality']) for r in self.rows['asset'])),
                   'relations': dict(Counter(r['relation_type']+' / '+r['match_status'] for r in self.rows['accessory_relation'])),
                   'relations_source': dict(self.relations_summary),
                   'cases': dict(Counter(r['source_kind'] for r in self.rows['solution_case'])),
                   'bom': dict(Counter(r['match_status'] for r in self.rows['case_bom'])),
                   'documents': dict(Counter(r['doc_type'] for r in self.rows['document']))}
        (report / '清洗统计.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')


def export_csv(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fields)
        writer.writeheader()
        writer.writerows(rows)
