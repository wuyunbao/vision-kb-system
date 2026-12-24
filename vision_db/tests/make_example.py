"""生成仅用于空白测试库的合成数据，覆盖全部清洗文件。"""
import csv

import json
from pathlib import Path
from collections import defaultdict

root=Path(__file__).resolve().parents[1]
contract=json.loads((root/'contract.json').read_text())
rows=defaultdict(list)
def add(t,**kw):
    cols=contract[t]
    assert not kw.keys()-cols['columns'].keys(),(t,kw)
    assert set(cols['required'])<=kw.keys(),(t,cols['required'])
    rows[t].append(kw)

b='demo-batch'
ok='approved'
stamp='2026-01-01T00:00:00Z'
h='0'*64
add('import_batch',batch_id=b,source_version='demo',pipeline_version='1',note='仅测试，全部虚构')
add('brand',brand_id='demo',name_zh='测试品牌',name_en='DEMO')
add('alias',alias_id='a',kind='brand',alias_text='示例品牌',canonical_text='DEMO',brand_id='demo',evidence='test')
for fam in ('camera','camera3d','lens','light','controller','reader'):
    cat='demo_'+fam
    add('category',category_id=cat,family=fam,name_zh='测试'+fam)
    add('product',product_id='p_'+fam,category_id=cat,family=fam,brand_id='demo',model_raw='D-'+fam,model_search='d-'+fam,model_kind='exact')
    add('variant',variant_id=fam,product_id='p_'+fam,family=fam,variant_key='base',attributes={},status=ok,is_orderable=True,batch_id=b)
    add('spec_common',variant_id=fam,width_mm='20')
    add('source_row',batch_id=b,source_table=cat,source_path=cat+'.csv',file_sha256=h,record_no=1,physical_line=2,raw_data={'width':'20 mm'},disposition='mapped',variant_id=fam)
    add('field_dictionary',source_table=cat,source_field='width',category_id=cat,label_zh='外形宽度',targets=['spec_common.width_mm'],data_type='numeric',unit='mm',parse_rule='提取毫米数')
    add('spec_value',batch_id=b,source_table=cat,record_no=1,source_field='width',target_key='spec_common.width_mm',raw_value='20 mm',value_num='20',unit='mm',status='ok')
add('data_issue',issue_id='i',batch_id=b,source_path='demo',locator='p1',issue_type='missing',severity='warning',reason='手册缺失',status='open')
add('spec_camera',variant_id='camera',width_px=2448,height_px=2048,pixel_um='3.45',fps='24.2')
add('spec_camera3d',variant_id='camera3d',x_resolution_mm='0.016')
add('spec_reader',variant_id='reader',symbologies=['QR','DataMatrix'])
add('spec_lens',variant_id='lens',wd_min_mm='65',wd_max_mm='340')
add('spec_light',variant_id='light',has_hole=False,is_parallel=True)
add('spec_controller',variant_id='controller',delay_op='<',delay_us='15',channels=4)
for v in ['camera','lens']:
    add('variant_interface',variant_id=v,kind='mount',interface_code='C')
add('accessory_relation',relation_id='rel',source_variant_id='camera',relation_type='mount',target_level='variant',target_raw='D-lens',target_variant_id='lens',match_status='candidate',evidence='接口相同，待核对靶面',status='pending',batch_id=b)
add('compatibility_rule',rule_id='r',version='1',rule_type='hard',subject_type='camera',object_type='lens',missing_action='review',description='核对接口',evidence='test',status='pending')
add('asset',asset_id='img',batch_id=b,original_path='demo.png',purpose='dimension',quality='missing',decoded=False,displayable=False,status='pending')
add('variant_asset',variant_id='camera',asset_id='img',is_shared=True,evidence='test',status='pending')
add('document',document_id='doc',batch_id=b,title='示例手册',doc_type='manual',source_path='demo.md',text_quality='ok',image_status='missing',is_current=True,redacted=True,status=ok)
add('document_product',link_id='dp',document_id='doc',product_id='p_camera',evidence='test',confidence='1',status=ok)
add('chunk',chunk_id='ch',document_id='doc',seq=1,kind='text',body='示例，含换行\n第二行',anchor='sec1',redacted=True,status=ok)
add('asset_chunk',asset_id='img',chunk_id='ch',locator='sec1',status='pending')
add('solution_case',case_id='c',document_id='doc',locator='sec1',source_kind='other',title='教学案例',redacted=True,status=ok)
for tid in ('detection','positioning'):
    add('case_task',task_id=tid,case_id='c',task_type=tid,original_name=tid,evidence='test')
    add('case_bom_task',case_id='c',bom_id='line1',task_id=tid)
add('case_bom',bom_id='line1',case_id='c',line_no=1,component='共用相机',variant_id='camera',match_status='matched',qty=1,unit='台',share_key='cam1',evidence='test')
add('case_bom',bom_id='line2',case_id='c',line_no=2,component='工控机',match_status='missing',qty=1,unit='台',evidence='test')
add('case_bom',bom_id='line3',case_id='c',line_no=3,component='采集卡',match_status='unneeded',evidence='test')
add('case_asset',link_id='ca',case_id='c',asset_id='img',locator='sec1',status='pending')
add('pricing_rule',pricing_rule_id='pr',version='demo',description='仅演示',parameters={},evidence='test',status=ok,approved_by='demo',approved_at=stamp)
# 价格区间重叠测试使用合成规格数作为占位值，禁止用于业务报价。
add('product_price',price_id='px',variant_id='camera',customer_ref='test',price_version='demo',unit='台',currency='CNY',tax_included=True,unit_price=str(len(rows['variant'])),min_qty=1,pricing_rule_id='pr',valid_from='2026-01-01',evidence='test',status=ok,approved_by='demo',approved_at=stamp)
assert rows.keys()==contract.keys()
(root/'example').mkdir(exist_ok=True)
for t,s in contract.items():
    with (root/'example'/(t+'.'+s['format'])).open('w',encoding='utf-8',newline='') as f:
        if s['format']=='csv':
            w=csv.DictWriter(f,fieldnames=list(s['columns']))
            w.writeheader()
            for r in rows[t]:
                w.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict,bool)) else v for k,v in r.items()})
        else:
            for r in rows[t]:
                print(json.dumps(r,ensure_ascii=False),file=f)
print(sum(map(len,rows.values())))
