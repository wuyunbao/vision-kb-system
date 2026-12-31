-- v1.1 后执行。视图实时复核每一条关联，撤审后无需重新构建离线索引。
BEGIN;
SET LOCAL search_path = vision, pg_catalog;
SET LOCAL lock_timeout = '8s';
CREATE INDEX IF NOT EXISTS published_asset_hash ON asset(sha256) WHERE displayable;
CREATE INDEX IF NOT EXISTS case_image_reverse ON case_asset(asset_id) WHERE status='approved';
CREATE INDEX IF NOT EXISTS published_model ON product(lower(model_raw)) WHERE model_kind='exact';

CREATE OR REPLACE VIEW v_image_links AS
 WITH links AS (
  SELECT va.asset_id, 'product' AS source_kind, c.variant_id::text AS source_id,
         c.model_raw::text AS title, c.name_zh||'/'||c.name_en AS brand,
         c.product_id::text AS product_id, NULL::text AS document_id, NULL::text AS case_id,
         NULL::integer AS page_from, NULL::text AS section_path,
         CASE WHEN va.is_shared THEN '系列通用示意，尺寸以参数表为准' END AS caption,
         c.description AS context
    FROM variant_asset va JOIN v_catalog c USING(variant_id)
   WHERE va.status='approved' AND va.conflict_note IS NULL
  UNION ALL
  SELECT i.asset_id,'chunk',c.chunk_id,c.title,NULL,NULL,c.document_id,m.case_id,
         c.page_from,c.section_path,i.caption,c.body
    FROM v_chunk_images i JOIN v_chunks c USING(chunk_id)
    LEFT JOIN v_case_chunks m USING(chunk_id,document_id)
  UNION ALL
  SELECT i.asset_id,'case',s.case_id,s.title,NULL,NULL,NULL,s.case_id,
         NULL,NULL,i.caption,concat_ws(' ',s.industry,s.workpiece,s.material,s.architecture)
    FROM v_case_images i JOIN v_cases s USING(case_id)
 )
 SELECT l.*, a.sha256, a.purpose, a.width_px, a.height_px, a.format
 FROM links l JOIN asset a USING(asset_id)
 WHERE a.status='approved' AND a.displayable AND upper(a.format) IN ('PNG','JPEG','JPG','WEBP');
COMMENT ON VIEW v_image_links IS '每行一条已审关联。source_id 指向规格、切片或案例，禁止把系列共图当作唯一型号。';
COMMIT;
