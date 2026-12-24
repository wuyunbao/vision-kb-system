"""Run from any directory using Python 3.11+ and the local source bundle."""
import argparse
import shutil
import json
import sys
from pathlib import Path

from clean import Batch
from common import PROJECT
from catalogs import spreadsheet_labels
from corpus import Corpus
from relationships import dimensions, relations


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source', type=Path, default=PROJECT/'小百科资料/小百科资料（提供给第三方）')
    cli.add_argument('--output', type=Path, default=PROJECT/'clean_v1')
    cli.add_argument('--soffice', default=shutil.which('soffice'))
    cli.add_argument('--case-rules', type=Path, help='本地复核后的多任务案例映射 JSON')
    cli.add_argument('--products-only', action='store_true', help='只构建产品、关系和尺寸图阶段')
    args = cli.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        cli.error('输出目录必须位于原始资料目录之外')
    if args.products_only and (output/'document.csv').exists() and (output/'document.csv').stat().st_size > 450:
        cli.error('阶段重建请使用独立输出目录')
    if not args.soffice:
        cli.error('未找到 LibreOffice，请通过 --soffice 指定路径')
    output.mkdir(exist_ok=True, parents=True)
    labels, aliases = spreadsheet_labels(source, args.soffice)
    rules = json.loads(args.case_rules.read_text(encoding='utf-8')) if args.case_rules else {}
    batch = Batch(source, output, rules)
    batch.catalogs(labels, aliases)
    print('产品与规格', flush=True)
    batch.specifications()
    print('配件候选及兼容规则', flush=True)
    relations(batch)
    print('尺寸图逐份解码', flush=True)
    dimensions(batch)
    if not args.products_only:
        Corpus(batch).run()
    batch.write()
    print(f'已输出 {len(batch.rows)} 张表 / {sum(map(len,batch.rows.values()))} 行', flush=True)


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main()
