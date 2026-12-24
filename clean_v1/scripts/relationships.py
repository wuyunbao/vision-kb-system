"""Accessory candidates and mechanical drawing references."""
import ast
import re
from collections import defaultdict

from PIL import Image

from common import ident, norm


def relations(batch):
    products, variants = batch.products, batch.variants
    mounted = defaultdict(set)
    for row in batch.rows['variant_interface']:
        vid = row['variant_id']
        if row['kind'] == 'mount' and products[variants[vid][0]]['family'] == 'lens':
            mounted[row['interface_code']].add(vid)
    ctrl = defaultdict(list)
    ctrl_variants = defaultdict(list)
    for pid, product in products.items():
        if product['family'] == 'controller':
            ctrl[product['model_search']].append(pid)
    for vid, (pid, _, _, _) in variants.items():
        if products[pid]['family'] == 'controller':
            ctrl_variants[pid].append(vid)

    def add(vid, relation_type, level, raw, match, evidence, **kwargs):
        batch.add('accessory_relation', relation_id=ident('ar', vid, relation_type, level, raw, match),
                  source_variant_id=vid, relation_type=relation_type, target_level=level,
                  target_raw=raw, match_status=match, evidence=evidence, status='pending', batch_id=batch.batch, **kwargs)

    old_path = '补充资料/_生成脚本/gen_03_relations.py'
    tree = ast.parse((batch.source / old_path).read_text())
    literals = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                and n.targets[0].id in {'rules', 'iface_bw'}}
    for row in batch.rows['variant_interface']:
        vid, kind, code = (row[k] for k in ('variant_id', 'kind', 'interface_code'))
        pid, _, path, locator = variants[vid]
        family = products[pid]['family']
        evidence = f'{path} {locator} / {row["details"]["source_field"]}'
        if kind == 'mount' and family in {'camera', 'camera3d', 'reader'}:
            add(vid, 'lens_mount', 'interface', code, 'candidate' if mounted[code] else 'missing',
                evidence, conditions={'lens_variant_count': len(mounted[code]), 'required_checks':
                                      ['靶面覆盖', '分辨率', '法兰距', '工作距离', '转接']})
        if kind == 'data':
            key = 'CoaXPress' if code.upper().startswith('CXP') else code
            if key in literals['iface_bw']:
                cable, bandwidth = literals['iface_bw'][key]
                add(vid, 'data_cable', 'category', cable, 'candidate', evidence + '；硬件选型指南.md',
                    conditions={'interface': code, 'nominal_or_reference_bandwidth': bandwidth,
                                'check': '按实际接口型号、带宽、线长及现场条件复核'})
                if key in {'Camera Link', 'CoaXPress'}:
                    add(vid, 'frame_grabber', 'category', key + ' 采集卡', 'candidate', evidence,
                        conditions={'check': '核对接口版本、通道数与吞吐量'})

    _controllers(batch, variants, products, ctrl, add)
    _rules(batch, literals, old_path)


def dimensions(batch):
    root = batch.source / '_尺寸图'
    paths = {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*.png'))}
    folded = defaultdict(list)
    for p in paths:
        folded[p.casefold()].append(p)
    groups = defaultdict(list)
    for vid, source_path, locator, ref, model in batch.image_refs:
        key = ref.strip().replace('\\', '/')
        table = batch.products[batch.variants[vid][0]]['category_id']
        if not key:
            batch.stats[table]['missing_drawing'] += 1
            batch.issue(source_path, locator, '来源无尺寸图字段或引用', variant=vid,
                        field='dimension', kind='drawing_unsupplied', impact='该规格暂无尺寸图')
            continue
        actual = key if key in paths else None
        if actual is None and len(folded[key.casefold()]) == 1:
            actual = folded[key.casefold()][0]
            batch.stats[table]['casefold_drawing'] += 1
            batch.issue(source_path, locator, '以完整路径核对并修正大小写', variant=vid, field='dimension',
                        raw=ref, kind='drawing_casefold', severity='info', impact='部署需使用实际路径',
                        action=f'使用 {actual}')
        if actual is None:
            batch.stats[table]['missing_drawing'] += 1
            batch.issue(source_path, locator, '完整引用路径未找到唯一实物', variant=vid, field='dimension',
                        raw=ref, kind='drawing_missing', impact='该规格的尺寸图不可用',
                        action='索取原图与完整路径映射')
        groups[actual or key].append((vid, source_path, locator, ref, model))
    dimensions_by_variant = {r['variant_id']: tuple(r.get(k) for k in ('length_mm','width_mm','height_mm'))
                             for r in batch.rows['spec_common']}
    linked = set()
    for key in sorted(paths.keys() | groups.keys()):
        refs = groups[key]
        _dimension_group(batch, key, paths.get(key), refs, dimensions_by_variant, linked)


def _controllers(batch, variants, products, ctrl, add):
    source_refs = [r['raw_data']['supportcontroller'] for r in batch.rows['source_row']
                   if r['raw_data'].get('supportcontroller', '').strip()]
    batch.relations_summary.update(raw_controller_rows=len(source_refs), raw_controller_forms=len(set(source_refs)),
                                   whole_reference_exact_rows=sum(norm(v).casefold() in ctrl for v in source_refs))
    missing_refs = set()
    for vid, (pid, row, path, locator) in variants.items():
        value = norm(row.get('supportcontroller', ''))
        if not value:
            continue
        evidence = f'{path} {locator} / supportcontroller'
        excluded = re.findall(r'\(([^()]+?)除外\)', value)
        main = re.sub(r'\([^()]+?除外\)', '', value)
        fragments = re.split(r'(?<=[\w-])(?=(?:OPT|JL|LC)-)', main, flags=re.I)
        tokens = [token for fragment in fragments for token in re.findall(
            r'(?:OPT|JL|LC)-[A-Z0-9]+(?:-[A-Z0-9]+)*\s*(?:(?:恒压|恒流)?系(?:列)?)?', fragment, re.I)]
        if not tokens:
            tokens = [main]
        batch.relations_summary['split_controller_variants'] += len(tokens) > 1
        for token in dict.fromkeys(x.strip() for x in tokens):
            is_series = token.endswith(('系','系列'))
            model = re.sub(r'\s*(?:恒压|恒流)?系(?:列)?$', '', token).strip()
            hits = ctrl.get(model.casefold(), [])
            if is_series:
                candidates = [name for name in ctrl if name.startswith(model.casefold()+'-') or name == model.casefold()]
                match, level, target = 'series', 'series', {}
            elif len(hits) == 1:
                match, level, target = 'exact', 'model', {'target_product_id': hits[0]}
                candidates = [model.casefold()]
            else:
                candidates = []
                match, level, target = 'missing', 'model', {}
            add(vid, 'light_controller', level, token, match, evidence, **target,
                exclusions=excluded or None, conditions={'source_reference': value,
                    'matched_controller_models': [products[p]['model_raw'] for k in candidates for p in ctrl[k]],
                    'required_checks': ['驱动模式', '单通道功率及余量', '输出电压/电流', '通道数', '接头', '外触发', '延迟'],
                    'parameters_available': bool(candidates)})
            if not candidates and token not in missing_refs:
                missing_refs.add(token)
                batch.issue(path, locator, '控制器引用未找到可校核参数', variant=vid,
                            field='supportcontroller', raw=token, kind='missing_controller',
                            action='请资料方提供该型号或系列的规格书与适用范围')
        for token in dict.fromkeys(excluded):
            add(vid, 'light_controller_exclusion', 'model', token, 'excluded', evidence)


def _rules(batch, literals, old_path):
    for a, b, description, original, decision, note, evidence in literals['rules']:
        kind = 'technical' if a == 'SQL生成' else 'exclusive' if '互斥' in decision else {
            '硬约束': 'hard', '软约束': 'soft'}.get(original, 'pending')
        machine = {
            '靶面尺寸 ≥ 相机芯片尺寸': ('lens.image_circle_mm', '>=', 'camera.sensor_diagonal_mm', None, 'mm'),
            '镜头接口 = 相机镜头接口': ('lens.mount', '=', 'camera.mount', None, None),
            '镜头分辨率 ≥ 相机极限分辨率': ('lens.resolution', '>=', 'camera.required_resolution', None, None),
            '控制器单通道功率 ≥ 光源额定功率 × 1.2': ('spec_controller.channel_output_w','>=','spec_common.power_w × 1.2', '1.2','W'),
            '控制器通道数 ≥ 光源路数': ('spec_controller.channels','>=','spec_light.channels',None,'路'),
            '频闪同步时控制器必须支持外触发': ('spec_controller.external_trigger','=','true',None,None),
            'hole（中孔）与 parallel（平行）互斥': ('spec_light.has_hole','NOT BOTH','spec_light.is_parallel',None,None),
        }
        lhs, op, rhs, threshold, unit = machine.get(description, (None,)*5)
        batch.add('compatibility_rule', rule_id=ident('rule', description), version='v1',
                  rule_type=kind, subject_type=a, object_type=b, lhs=lhs, operator=op, rhs=rhs,
                  threshold=threshold, unit=unit, conditions={'source_note': note, 'original_decision': decision,
                     'spot_check': '另核对响应延迟和脉宽' if '外触发' in description else None},
                  missing_action={'hard':'block','soft':'warn','technical':'skip'}.get(kind, 'review'),
                  description=description, evidence=f'{evidence}；{old_path} 规则列表', status='pending')


def _dimension_group(batch, key, path, refs, dimensions_by_variant, linked):
    aid = ident('im', '_尺寸图', key)
    width = height = form = digest = storage = None
    decoded = False
    shared = len({r[4] for r in refs}) > 1
    dimension_choices = {dimensions_by_variant[r[0]] for r in refs}
    discrepancy = shared and len(dimension_choices) > 1
    wrong = key.endswith('/Raythink/F384.png') and any(r[4] != 'F384' for r in refs)
    quality = 'missing'
    if path:
        relative = path.relative_to(batch.source).as_posix()
        storage = path.relative_to(batch.output.parent).as_posix() if path.is_relative_to(batch.output.parent) else relative
        digest = batch.files[relative]
        try:
            with Image.open(path) as image:
                image.load()
                width, height = image.size
                form = image.format
                decoded = True
            quality = 'orphan' if not refs else 'low_res' if width < 400 else 'review' if wrong or discrepancy or form != 'PNG' else 'ok'
        except (OSError, ValueError, Image.DecompressionBombError):
            quality = 'undecodable'
        if not refs or (decoded and width < 400) or (decoded and form != 'PNG') or not decoded:
            for condition, reason in [
                (not refs, '未被产品路径引用'),
                (decoded and width < 400, '宽度不足 400 px'),
                (decoded and form != 'PNG', f'扩展名为 PNG，实际解码格式为 {form}'),
                (not decoded, '无法完整解码'),
            ]:
                if condition:
                    batch.issue(relative, '图像文件', reason, kind='drawing_quality',
                                impact='不可展示，保留原件', action='补充原图或核对规格索引')
    batch.add('asset', asset_id=aid, batch_id=batch.batch, original_path='_尺寸图/' + key,
              storage_key=storage, sha256=digest, format=form, width_px=width, height_px=height,
              purpose='dimension', quality=quality, decoded=decoded, displayable=quality == 'ok',
              status='approved' if quality == 'ok' else 'pending')
    if discrepancy or wrong:
        batch.issue('_尺寸图/' + key, '引用组', '引用型号与图名不符或共用图外形参数不一致',
                    kind='drawing_conflict', raw=' / '.join(sorted({r[4] for r in refs})),
                    impact='关联需复核，禁止用图推断尺寸', action='核对厂商实际图纸及共用范围')
    for vid, source_path, locator, ref, model in refs:
        if (vid, aid) in linked:
            continue
        linked.add((vid, aid))
        review = discrepancy or (wrong and model != 'F384')
        batch.add('variant_asset', variant_id=vid, asset_id=aid,
                  evidence=f'{source_path} {locator} / dimension = {ref}', is_shared=shared,
                  conflict_note=('图名为 F384，关联型号需核实' if wrong and model != 'F384' else
                                 '共用图外形参数有差异，尺寸以参数表为准' if discrepancy else None),
                  status='approved' if quality == 'ok' and not review else 'pending')
