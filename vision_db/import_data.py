"""UTF-8 CSV / JSONL -> vision. Validate and roll back unless --commit."""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONTRACT = json.loads((ROOT / 'contract.json').read_text(encoding='utf-8'))
csv.field_size_limit(64 * 1024 * 1024)


def unique_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError('JSON 键重复 ' + k)
        obj[k] = v
    return obj


def convert(value, typ):
    if value is None or value == '':
        return None
    if typ == 'jsonb':
        if isinstance(value, str):
            value = json.loads(value, object_pairs_hook=unique_keys)
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    if isinstance(value, (dict, list)):
        raise ValueError('该列不能接收嵌套对象')
    text = str(value)
    if typ in ('code','review_state') and (not text.strip() or text != text.strip()):
        raise ValueError('标识不能为空或含首尾空格')
    if typ in ('numeric', 'amount', 'pos', 'integer'):
        if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',text):
            raise ValueError('必须填有限数字，不带单位')
    if typ == 'boolean' and text.lower() not in ('true','false'):
        raise ValueError('布尔值请使用 true 或 false')
    return text


def records(path, spec):
    columns = list(spec['columns'])
    required = set(spec['required'])
    with path.open(encoding='utf-8-sig', newline='') as f:
        if spec['format'] == 'csv':
            src = csv.DictReader(f,strict=True)
            if src.fieldnames != columns:
                raise ValueError(f'{path.name} 表头或列顺序不匹配，请使用 templates')
        else:
            src = f
        for num, raw in enumerate(src, 1):
            key = ''
            try:
                if isinstance(raw,str):
                    raw = json.loads(raw,object_pairs_hook=unique_keys)
                    if not isinstance(raw,dict):
                        raise ValueError('需要一个 JSON 对象')
                elif None in raw or None in raw.values():
                    raise ValueError('CSV 列数错误')
                if raw.keys()-spec['columns'].keys():
                    raise ValueError('未知列 '+str(raw.keys()-spec['columns'].keys()))
                row=[]
                for key, typ in spec['columns'].items():
                    value=convert(raw.get(key),typ)
                    if key in required and (value is None or not value.strip()):
                        raise ValueError('必填列缺失')
                    row.append(value)
            except (ValueError,TypeError) as exc:
                raise ValueError(f'{path.name} 记录 {num} 列 {key} {exc}') from exc
            yield row


def load(db, folder):
    expected = {name+'.'+s['format'] for name,s in CONTRACT.items()}
    unknown={f.name for f in folder.iterdir() if f.suffix.lower() in ('.jsonl','.csv')} - expected
    if unknown:
        raise ValueError('未识别的交付文件 '+str(sorted(unknown)))
    db.execute("SET LOCAL search_path TO pg_catalog,vision")
    db.execute("SET LOCAL lock_timeout='10s'")
    db.execute("SELECT pg_advisory_xact_lock(620021,1)")
    total=0
    for name,spec in CONTRACT.items():
        path=folder/(name+'.'+spec['format'])
        if not path.is_file():
            continue
        # 只使用随代码发布的固定契约，输入文件不能指定表名或 SQL。
        cols=','.join('"'+c+'"' for c in spec['columns'])
        pk=','.join('"'+c+'"' for c in spec['pk'])
        stage='stg_'+name
        target='vision.'+name
        db.execute(f'CREATE TEMP TABLE {stage} ON COMMIT DROP AS SELECT {cols} FROM {target} WITH NO DATA')
        n=0
        with db.cursor() as cur:
            with cur.copy(f'COPY pg_temp.{stage} ({cols}) FROM STDIN') as cp:
                for row in records(path,spec):
                    cp.write_row(row)
                    n+=1
        if not n:
            continue
        db.execute(f'ALTER TABLE pg_temp.{stage} ADD PRIMARY KEY ({pk})')
        inserted=db.execute(f'INSERT INTO {target} ({cols}) SELECT {cols} FROM pg_temp.{stage} '
                            f'ON CONFLICT ({pk}) DO NOTHING').rowcount
        mismatch=' OR '.join(f's."{c}" IS DISTINCT FROM t."{c}"' for c in spec['columns'])
        key=db.execute(f'SELECT {pk} FROM pg_temp.{stage} s JOIN {target} t USING ({pk}) '
                       f'WHERE {mismatch} LIMIT 1').fetchone()
        if key:
            raise ValueError(f'{name} 已有相同主键但内容不同 {key}，须先审核变更')
        total+=n
        print(f'{name}  输入 {n}  新增 {inserted}  已存在 {n-inserted}')
    if not total:
        raise ValueError('没有可导入的记录')
    if db.execute('SELECT 1 FROM vision.v_price_conflicts LIMIT 1').fetchone():
        raise ValueError('已审核价格的日期和数量区间重叠')
    return total


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--commit',action='store_true',help='通过所有校验后提交，默认回滚')
    args=parser.parse_args()
    import psycopg
    with psycopg.connect('') as db:
        total=load(db,args.folder)
        if args.commit:
            db.commit()
        else:
            db.rollback()
    print('共',total,'行，','已提交' if args.commit else '验证通过，已回滚')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('整批未提交。',exc,file=sys.stderr)
        sys.exit(1)
