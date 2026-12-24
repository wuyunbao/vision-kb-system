"""针对已导入 example 的独立测试库，全部测试事务回滚。加 --source 可只读测试原 CSV。"""
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from import_data import CONTRACT,load

def expect_error(sql, typ):
    try:
        with db.transaction():
            db.execute(sql)
    except typ:
        return
    raise AssertionError(sql)

def write_csv(folder,table,rows):
    with (folder/(table+'.csv')).open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(CONTRACT[table]['columns']))
        w.writeheader()
        w.writerows(rows)

def raw_pass(folder,source):
    for t in ('brand','category'):
        shutil.copy(ROOT/'reference'/(t+'.csv'),folder)
    write_csv(folder,'import_batch',[dict(batch_id='test-raw',source_version='test',pipeline_version='test')])
    with (folder/'source_row.jsonl').open('w',encoding='utf8') as out:
        for p in sorted(source.glob('*.csv')):
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            with p.open(encoding='utf-8-sig',newline='') as f:
                for i,row in enumerate(csv.DictReader(f),1):
                    print(json.dumps(dict(batch_id='test-raw',source_table=p.stem,source_path=p.name,
                        file_sha256=digest,record_no=i,raw_data=row,disposition='review',
                        reason='临时测试，尚未清洗'),ensure_ascii=False),file=out)
    load(db,folder)
    stats=db.execute("""SELECT count(*),count(distinct source_table),
           count(distinct raw_data->>'brand') FROM vision.source_row WHERE batch_id='test-raw'""").fetchone()
    assert stats==(8488,25,14),stats
    count=db.execute("""SELECT count(distinct (source_table,k)) FROM vision.source_row,
            lateral jsonb_object_keys(raw_data) keys(k) WHERE batch_id='test-raw'""").fetchone()[0]
    assert count==517,count
    print('原始记录、文件、品牌、字段检查通过',stats,count)
    db.rollback()
    assert db.execute("SELECT count(*) FROM vision.source_row WHERE batch_id='test-raw'").fetchone()[0]==0

with psycopg.connect('') as db:
    db.execute('SET LOCAL search_path=vision,pg_catalog')
    assert db.execute("SELECT count(*) FROM v_catalog WHERE brand_id='demo'").fetchone()[0]==6
    assert db.execute("SELECT count(*) FROM v_dimensions WHERE asset_id='img'").fetchone()[0]==0
    assert db.execute("SELECT count(*) FROM v_verified_accessories WHERE relation_id='rel'").fetchone()[0]==0
    assert db.execute("SELECT count(*) FROM v_quote_prices WHERE price_id='px'").fetchone()[0]==1
    assert db.execute("SELECT count(*) FROM v_chunks WHERE chunk_id='ch'").fetchone()[0]==1
    db.execute("UPDATE document SET redacted=false WHERE document_id='doc'")
    assert db.execute("SELECT count(*) FROM v_chunks WHERE chunk_id='ch'").fetchone()[0]==0
    expect_error("INSERT INTO spec_camera(variant_id) VALUES ('lens')",psycopg.errors.ForeignKeyViolation)
    expect_error("UPDATE spec_lens SET wd_min_mm=999 WHERE variant_id='lens'",psycopg.errors.CheckViolation)
    expect_error("UPDATE spec_light SET has_hole=true WHERE variant_id='light'",psycopg.errors.CheckViolation)
    expect_error("UPDATE asset SET displayable=true WHERE asset_id='img'",psycopg.errors.CheckViolation)
    expect_error("UPDATE product_price SET unit_price=-1 WHERE price_id='px'",psycopg.errors.CheckViolation)
    db.execute("""INSERT INTO generation_record(generation_id,request_id,revision,actor_ref,input_snapshot,state)
        VALUES ('g1','request',1,'demo','{}','running')""")
    expect_error("INSERT INTO quote_snapshot(generation_id,quote_status,total,lines) VALUES('g1','partial',0,'[]')",psycopg.errors.CheckViolation)
    db.execute("INSERT INTO quote_snapshot(generation_id,quote_status,lines) VALUES('g1','unpriced','[]')")
    db.execute("""INSERT INTO feedback_record(feedback_id,generation_id,reporter_ref,issue_type,comment_text,status)
                VALUES('fb','g1','demo','missing','test','pending')""")
    db.execute("""INSERT INTO audit_log(actor_ref,object_type,object_key,action,feedback_id)
                VALUES ('demo','generation_record','g1','review','fb')""")
    db.rollback()
    for t in ('product_price','brand'):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            with (ROOT/'example'/(t+'.csv')).open() as f:
                row=next(csv.DictReader(f))
            if t=='product_price':
                row.update(price_id='overlap',min_qty='5')
            else:
                row.update(name_zh='不允许覆盖')
            write_csv(folder,t,[row])
            write_csv(folder,'import_batch',[dict(batch_id='bad-batch',source_version='test',pipeline_version='1')])
            try:
                with db.transaction():
                    load(db,folder)
            except ValueError as exc:
                assert ('重叠' if t=='product_price' else '相同主键') in str(exc)
            else:
                raise AssertionError(t)
            assert db.execute("SELECT count(*) FROM vision.import_batch WHERE batch_id='bad-batch'").fetchone()[0]==0
            db.rollback()
    print('约束、发布视图、运行留痕、价格冲突与整批回滚通过')
    if '--source' in sys.argv:
        with TemporaryDirectory() as tmp:
            raw_pass(Path(tmp),Path(sys.argv[sys.argv.index('--source')+1]))
    db.rollback()
