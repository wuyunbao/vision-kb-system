"""Check the delivered files and source evidence before the PostgreSQL dry run."""
import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image

from common import DB, PROJECT, CONTRACT, csv_rows, sha

sys.path.insert(0, str(DB))
from import_data import records


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', nargs='?', type=Path, default=PROJECT/'clean_v1')
    cli.add_argument('--source', type=Path, default=PROJECT/'小百科资料/小百科资料（提供给第三方）')
    args = cli.parse_args()
    folder, source = args.folder.resolve(), args.source.resolve()
    sizes = {}
    prepared = {}
    for table, spec in CONTRACT.items():
        path = folder / f'{table}.{spec["format"]}'
        sizes[table] = sum(1 for _ in records(path, spec))
        if spec['format'] == 'csv':
            prepared[table] = list(csv_rows(path))
        elif table != 'spec_value':
            with path.open(encoding='utf-8') as file:
                prepared[table] = [json.loads(line) for line in file]
    assert len(sizes) == 33 and sizes['product_price'] == sizes['pricing_rule'] == 0

    _check_sources(prepared, sizes, source, folder)
    _check_cases(prepared)
    _check_images(prepared, source, folder)


def _check_sources(prepared, sizes, source, folder):
    received = defaultdict(list)
    for row in prepared['source_row']:
        received[row['source_table']].append(row)
    assert len(received) == sizes['category'] == 25 and sizes['source_row'] == 8488
    assert sizes['brand'] == 14 and sizes['field_dictionary'] == 517
    assert sum(r['disposition'] == 'duplicate' for r in prepared['source_row']) == 8
    coverage = defaultdict(Counter)
    for table, rows in received.items():
        path = source / rows[0]['source_path']
        expected_hash = sha(path)
        assert all(r['file_sha256'] == expected_hash for r in rows)
        with path.open(encoding='utf-8-sig', newline='') as file:
            reader = csv.DictReader(file, strict=True)
            assert reader.fieldnames
            for i, received_row in enumerate(rows, 1):
                line = reader.line_num + 1
                raw = next(reader)
                assert received_row['record_no'] == i and received_row['physical_line'] == line
                assert received_row['raw_data'] == raw
                for key in raw:
                    coverage[table][key] += bool(raw[key].strip())
            assert next(reader, None) is None
    for row in prepared['field_dictionary']:
        assert int(row['nonempty_count']) == coverage[row['source_table']][row['source_field']]
    field_statuses = Counter()
    with (folder/'spec_value.jsonl').open() as file:
        by_record = defaultdict(set)
        for line in file:
            row = json.loads(line)
            by_record[row['source_table'], row['record_no']].add(row['source_field'])
            field_statuses[row['status']] += 1
        for row in prepared['source_row']:
            assert row['raw_data'].keys() == by_record[row['source_table'], row['record_no']]
    print('25 表，8488 原始行逐条核对，517 个表字段完整覆盖，8 条完全重复仍可反查')
    print('逐字段目标状态', dict(field_statuses))


def _check_cases(prepared):
    assert all(row['conflict_note'] != '系列通用示意，尺寸以参数表为准'
               for row in prepared['variant_asset'])
    lookup = defaultdict(set)
    for row in prepared['variant_interface']:
        if row['kind'] == 'mount':
            lookup[row['variant_id']].add(row['interface_code'])
    by_product = defaultdict(set)
    for row in prepared['variant']:
        by_product[row['product_id']].update(lookup[row['variant_id']])
    assert any({'M42', 'M58', 'F', 'C'} <= mounts for mounts in by_product.values())
    assert len(prepared['variant']) == 8480
    assert all(r['status'] == 'pending' and r['is_orderable'] == 'false' for r in prepared['variant'])
    cases = [r for r in prepared['solution_case'] if r['source_kind']=='implemented']
    bom = [b for b in prepared['case_bom'] if b['case_id'] in {c['case_id'] for c in cases}]
    case1 = [b['match_status'] for b in bom if b['case_id']==cases[0]['case_id']]
    case4 = [b['match_status'] for b in bom if b['case_id']==cases[3]['case_id']]
    assert len(cases) == 8 and len(bom) == 46
    assert Counter(case1) == {'matched':3, 'missing':2}
    assert 'unneeded' in case4 and 'missing' in case4
    assert sum(c['kind']=='faq' for c in prepared['chunk']) == 96
    assert Counter(c['source_kind'] for c in prepared['solution_case']) == {
        'industry':41, 'implemented':8, 'ai_example':10, 'qa_example':10,
    }
    assert sum(doc['doc_type'] == 'manual' for doc in prepared['document']) == 58
    assert sum(doc['doc_type'] == 'sdk' for doc in prepared['document']) == 4
    print('8 个落地案例的 46 行 BOM 及案例 1/4 抽查通过，41 个行业案例，20 个历史范例，96 条 FAQ')


def _check_images(prepared, source, folder):
    display = 0
    for row in prepared['asset']:
        if row['displayable'] == 'true':
            path = folder.parent / row['storage_key']
            if not path.is_file():
                path = source / row['storage_key']
            assert sha(path) == row['sha256']
            with Image.open(path) as image:
                image.load()
                assert image.size == (int(row['width_px']),int(row['height_px']))
            display += 1
    assert len([r for r in prepared['asset'] if r['purpose']=='dimension' and r['sha256']]) == 2871
    assert display == 2524
    print(f'{display} 张可展示图逐张验证 SHA-256、解码和像素尺寸')
    print('全部 33 个交付文件通过 import_data.records 格式验证，两个价格表为空模板')


if __name__ == '__main__':
    main()
