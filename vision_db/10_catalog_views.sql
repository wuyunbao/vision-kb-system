-- 跨模块使用的最小只读投影。系列参数只供查阅，不能加入选型池。
BEGIN;
SET LOCAL search_path = vision, pg_catalog;
SET LOCAL lock_timeout = '8s';
CREATE OR REPLACE VIEW v_reference_models AS
SELECT v.variant_id, b.name_zh || '/' || b.name_en AS brand, p.family, p.category_id, cat.name_zh AS category_zh, p.model_raw, p.series, v.variant_key, p.model_kind,
       jsonb_strip_nulls(to_jsonb(sc)-ARRAY['variant_id','extra','supply_text']) AS common_spec,
       jsonb_strip_nulls((CASE p.family   WHEN 'camera' THEN to_jsonb(c0) WHEN 'camera3d' THEN to_jsonb(d0)   WHEN 'lens' THEN to_jsonb(l0) WHEN 'light' THEN to_jsonb(h0)   WHEN 'controller' THEN to_jsonb(k0) WHEN 'reader' THEN to_jsonb(r0) END)   -ARRAY['variant_id','family','controller_raw']) AS spec, i.data_interface, i.lens_mount, i.all_interfaces, NULL AS drawing_asset_id, NULL AS drawing_path, '合并/系列参数记录（' || p.model_kind || '），正式选型下单请确认具体子型号' AS drawing_notice
FROM vision.variant v
JOIN vision.product p USING (product_id)
JOIN vision.brand b USING (brand_id)
JOIN vision.category cat USING (category_id)
LEFT JOIN vision.spec_common sc USING (variant_id)
LEFT JOIN vision.spec_camera c0 USING (variant_id)
LEFT JOIN vision.spec_camera3d d0 USING (variant_id)
LEFT JOIN vision.spec_lens l0 USING (variant_id)
LEFT JOIN vision.spec_light h0 USING (variant_id)
LEFT JOIN vision.spec_controller k0 USING (variant_id)
LEFT JOIN vision.spec_reader r0 USING (variant_id)
LEFT JOIN LATERAL (  SELECT string_agg(interface_code, ', ' ORDER BY interface_code) FILTER (WHERE kind IN ('data','communication')) AS data_interface,          string_agg(interface_code, ', ' ORDER BY interface_code) FILTER (WHERE kind = 'mount') AS lens_mount,          jsonb_agg(jsonb_build_object('kind', kind, 'code', interface_code, 'ports', port_count)) AS all_interfaces
FROM vision.variant_interface WHERE variant_id = v.variant_id) i ON TRUE
WHERE v.status='approved' AND p.model_kind IN ('series','combined');

CREATE OR REPLACE VIEW v_accessory_models AS
SELECT r.source_variant_id, s.model_raw AS source_model, r.relation_type,
       t.model_raw AS target_model, t.model_raw AS target_raw, 'verified'::text AS match_status,
       r.relation_id AS evidence
FROM v_verified_accessories r
JOIN v_catalog s ON s.variant_id=r.source_variant_id
JOIN v_catalog t ON t.variant_id=r.target_variant_id;

CREATE OR REPLACE VIEW v_catalog_notices AS
SELECT i.variant_id, i.source_field, i.issue_type, i.severity
FROM data_issue i JOIN v_catalog c USING(variant_id)
WHERE i.severity IN ('warning','error') AND i.status <> 'resolved';

CREATE OR REPLACE VIEW v_drawing_notices AS
SELECT c.model_raw, a.purpose, a.quality, a.width_px, a.height_px,
       CASE WHEN va.conflict_note IS NOT NULL THEN '关联冲突' END AS conflict_note
FROM variant_asset va JOIN v_catalog c USING(variant_id) JOIN asset a USING(asset_id)
WHERE a.quality <> 'ok' OR NOT a.displayable OR va.conflict_note IS NOT NULL;
COMMIT;
