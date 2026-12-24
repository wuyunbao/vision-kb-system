-- 生产只读接口。可按实际 ID 参数化；缺值保持 NULL，不能解释为 0。
BEGIN READ ONLY;
-- Q1 一行一个规格，接口 JSON 数组独立聚合，避免与图片交叉重复。
SELECT c.name_zh,c.model_raw,s.variant_id,s.family,s.common_spec,s.spec,
 (s.spec->>'x_resolution_mm')::numeric AS x_resolution_mm,
 (SELECT jsonb_agg(jsonb_build_object('kind',i.kind,'interface',i.interface_code,'ports',i.port_count)
    ORDER BY i.kind,i.interface_code) FROM vision.v_interfaces i WHERE i.variant_id=s.variant_id) AS interfaces
FROM vision.v_specs s JOIN vision.v_catalog c USING(variant_id)
ORDER BY s.variant_id LIMIT 20;
-- Q2 共图提示只用于显示，图片哈希用于文件校验。每种规格可以有多张图。
SELECT d.variant_id,d.asset_id,d.is_shared,d.notice,m.storage_key,m.sha256,m.width_px,m.height_px
FROM vision.v_dimensions d JOIN vision.v_image_info m USING(asset_id) ORDER BY d.variant_id,d.asset_id LIMIT 20;
-- Q3 文档版本、原文定位、文本和多张内嵌图。version 允许 NULL，sha256 识别具体文件。
SELECT s.*,c.body,(SELECT jsonb_agg(to_jsonb(i) ORDER BY i.asset_id)
 FROM vision.v_chunk_image_sources i WHERE i.chunk_id=c.chunk_id) AS illustrations
FROM vision.v_chunk_sources s JOIN vision.v_chunks c USING(chunk_id)
ORDER BY s.document_id,s.seq LIMIT 20;
-- Q4 同一文档可含多个案例。实际使用时传入 case_id 并按 seq 排序。
SELECT m.case_id,m.case_title,m.document_id,m.seq,m.chunk_id,m.anchor,m.section_path,c.body
FROM vision.v_case_chunks m JOIN vision.v_chunks c USING(chunk_id)
ORDER BY m.case_id,m.seq LIMIT 30;
-- Q5 单独读案例图；勿与全部切片直接交叉连接。
SELECT s.case_id,s.title,i.task_id,i.asset_id,i.locator,i.caption,i.sha256,i.storage_key
FROM vision.v_cases s JOIN vision.v_case_image_sources i USING(case_id)
ORDER BY s.case_id,i.link_id LIMIT 20;
COMMIT;
