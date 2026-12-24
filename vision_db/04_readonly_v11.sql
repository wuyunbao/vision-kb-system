-- PostgreSQL 16。v1.0 已部署的库和新库都可执行。保留原只读视图的列顺序及授权。
BEGIN;
SET LOCAL search_path=vision,pg_catalog;
SET LOCAL lock_timeout='8s';

-- 仅迁移旧程序写出的固定普通提示。任何其他文字一律按冲突保留。
UPDATE variant_asset SET conflict_note=NULL
 WHERE is_shared AND conflict_note='系列通用示意，尺寸以参数表为准';
COMMENT ON COLUMN variant_asset.conflict_note IS '只记录实际冲突，正常共用由 is_shared 表示';
CREATE OR REPLACE VIEW v_dimensions AS
 SELECT va.variant_id,a.asset_id,a.storage_key,a.width_px,a.height_px,va.is_shared,
 CASE WHEN va.is_shared THEN '系列通用示意，尺寸以参数表为准' END AS notice
 FROM variant_asset va JOIN asset a USING(asset_id) JOIN v_catalog c USING(variant_id)
 WHERE va.status='approved' AND a.displayable AND a.purpose='dimension'
 AND (va.conflict_note IS NULL OR
      (va.is_shared AND va.conflict_note='系列通用示意，尺寸以参数表为准'));

-- 公开规格只关联已核准的可订购精确型号。每个规格一行，数值在 JSONB 中保留数字类型。
-- 排除未结构化 extra、原始配套说明及其他自由文本扩展。
CREATE OR REPLACE VIEW v_specs AS
 SELECT v.variant_id,v.product_id,v.category_id,v.family,v.model_raw,
 jsonb_strip_nulls(to_jsonb(sc)-ARRAY['variant_id','extra','supply_text']) AS common_spec,
 jsonb_strip_nulls((CASE v.family
   WHEN 'camera' THEN to_jsonb(c) WHEN 'camera3d' THEN to_jsonb(d)
   WHEN 'lens' THEN to_jsonb(l) WHEN 'light' THEN to_jsonb(h)
   WHEN 'controller' THEN to_jsonb(k) WHEN 'reader' THEN to_jsonb(r)
 END)-ARRAY['variant_id','family','controller_raw']) AS spec
 FROM v_catalog v
 LEFT JOIN spec_common sc USING(variant_id)
 LEFT JOIN spec_camera c USING(variant_id)
 LEFT JOIN spec_camera3d d USING(variant_id)
 LEFT JOIN spec_lens l USING(variant_id)
 LEFT JOIN spec_light h USING(variant_id)
 LEFT JOIN spec_controller k USING(variant_id)
 LEFT JOIN spec_reader r USING(variant_id);
CREATE OR REPLACE VIEW v_interfaces AS
 SELECT i.variant_id,i.kind,i.interface_code,i.port_count
 FROM variant_interface i JOIN v_catalog c USING(variant_id);

-- 以文档 ID 和原文锚点回查，不暴露本地原路径、受限外链或未审核段落。
CREATE OR REPLACE VIEW v_chunk_sources AS
 SELECT c.chunk_id,c.document_id,d.title,d.doc_type,d.version,d.sha256 AS document_sha256,
 c.seq,c.section_path,c.page_from,c.page_to,raw.anchor
 FROM v_chunks c JOIN document d USING(document_id) JOIN chunk raw USING(chunk_id,document_id);
CREATE OR REPLACE VIEW v_image_info AS
 SELECT a.asset_id,a.sha256,a.purpose,a.format,a.width_px,a.height_px,a.storage_key
 FROM asset a JOIN (
  SELECT asset_id FROM v_dimensions UNION SELECT asset_id FROM v_chunk_images
  UNION SELECT asset_id FROM v_case_images
 ) visible USING(asset_id)
 WHERE a.status='approved' AND a.displayable;
CREATE OR REPLACE VIEW v_chunk_image_sources AS
 SELECT i.chunk_id,i.asset_id,i.caption,ac.locator,m.sha256,m.storage_key,m.purpose
 FROM v_chunk_images i JOIN asset_chunk ac USING(chunk_id,asset_id)
 JOIN v_image_info m USING(asset_id);
CREATE OR REPLACE VIEW v_case_image_sources AS
 SELECT ca.link_id,ca.case_id,ca.task_id,ca.asset_id,ca.caption,ca.locator,
 m.sha256,m.storage_key,m.purpose
 FROM case_asset ca JOIN v_cases s USING(case_id) JOIN v_image_info m USING(asset_id)
 WHERE ca.status='approved';

-- 内部定位层。HTML 仅在一文一案时整篇归属；合集使用完整章节标题，
-- 不按数字前缀匹配，标题包含斜杠也保持原文。无匹配或多个匹配时不推断。
-- 在全部案例上消歧后才做审批过滤，避免未审案例的段落落入已审案例。
CREATE INDEX IF NOT EXISTS solution_case_doc_v11 ON solution_case(document_id);
CREATE OR REPLACE VIEW case_chunk AS
 WITH candidates AS (
  SELECT s.case_id,c.chunk_id,c.document_id,c.seq,
   CASE WHEN s.source_kind='industry' THEN 'single_html' ELSE 'section_title' END AS basis,
   count(*) OVER (PARTITION BY c.chunk_id) AS n
  FROM solution_case s JOIN chunk c USING(document_id) JOIN document d USING(document_id)
  WHERE (s.source_kind='industry' AND d.doc_type='industry_case'
      AND NOT EXISTS (SELECT FROM solution_case x WHERE x.document_id=s.document_id AND x.case_id<>s.case_id))
   OR (s.source_kind IN ('implemented','ai_example','qa_example')
      AND strpos(' / '||c.section_path||' / ',' / '||s.title||' / ')>0)
 )
 SELECT case_id,chunk_id,document_id,seq,basis FROM candidates WHERE n=1;
REVOKE ALL ON case_chunk FROM PUBLIC;
CREATE OR REPLACE VIEW v_case_chunks AS
 SELECT l.case_id,l.chunk_id,l.document_id,l.seq,l.basis,s.title AS case_title,
 c.section_path,c.page_from,c.page_to,c.anchor,c.version
 FROM case_chunk l JOIN v_cases s ON s.case_id=l.case_id
 JOIN v_chunk_sources c ON c.chunk_id=l.chunk_id AND c.document_id=l.document_id;
COMMENT ON VIEW case_chunk IS '内部核查用，含未审核关联。正式查询用 v_case_chunks。';
COMMIT;
