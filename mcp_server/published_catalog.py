"""只读适配 v1.1 视图。未审核、不可订购和非精确型号由 v_catalog 排除。"""

PUBLISHED_SQL = """
WITH published AS (
 SELECT c.variant_id AS id, c.product_id, c.variant_id, c.name_zh || '/' || c.name_en AS brand, c.model_raw AS model,
        CASE c.family WHEN 'camera' THEN '工业相机' WHEN 'camera3d' THEN '3D相机'
             WHEN 'lens' THEN '工业镜头' WHEN 'controller' THEN '光源控制器'
             WHEN 'reader' THEN '读码器' WHEN 'light' THEN '光源' END AS category,
        c.category_id, cat.name_zh AS category_zh, s.spec->>'sensor_format' AS sensor_format,
        CAST(COALESCE(s.spec->>'width_px', s.spec->>'depth_width_px') AS integer) AS resolution_w,
        CAST(COALESCE(s.spec->>'height_px', s.spec->>'depth_height_px') AS integer) AS resolution_h,
        CAST(s.spec->>'pixel_um' AS numeric) AS pixel_size_um,
        CAST(COALESCE(s.spec->>'fps', s.spec->>'line_rate_hz', s.spec->>'line_rate_max_hz', s.spec->>'reads_per_s') AS numeric) AS max_fps,
        i.interface, i.lens_mount, '参数库未收录' AS price_tier,
        CASE WHEN s.common_spec ?& ARRAY['length_mm','width_mm','height_mm']
             THEN concat_ws(' x ',s.common_spec->>'length_mm',s.common_spec->>'width_mm',
                            s.common_spec->>'height_mm') END AS dimensions_mm,
        d.asset_id AS drawing_asset_id, s.spec, s.common_spec,
        (SELECT jsonb_agg(jsonb_build_object(
            'variant_id',t.variant_id,'model',t.model_raw,'brand',t.name_zh || '/' || t.name_en,
            'relation_type',a.relation_type,'conditions',a.conditions,'exclusions',a.exclusions
         ) ORDER BY a.relation_id)
         FROM vision.v_verified_accessories a JOIN vision.v_catalog t ON t.variant_id=a.target_variant_id
         WHERE a.source_variant_id=c.variant_id AND (t.name_zh || '/' || t.name_en) IN :allowed_brands
        ) AS accessories,
        NULLIF(concat_ws(' | ', cat.name_zh, c.category_id, NULLIF(c.description, ''), NULLIF(s.spec::text, '{}'), d.notice), '') AS notes
 FROM vision.v_catalog c
 JOIN vision.category cat USING (category_id)
 JOIN vision.v_specs s USING (variant_id)
 LEFT JOIN LATERAL (
    SELECT string_agg(interface_code, ', ' ORDER BY interface_code)
             FILTER (WHERE kind IN ('data','communication')) AS interface,
           string_agg(interface_code, ', ' ORDER BY interface_code)
             FILTER (WHERE kind='mount') AS lens_mount
    FROM vision.v_interfaces WHERE variant_id=c.variant_id
 ) i ON TRUE
 LEFT JOIN LATERAL (
    SELECT asset_id, notice FROM vision.v_dimensions
    WHERE variant_id=c.variant_id ORDER BY is_shared, asset_id LIMIT 1
 ) d ON TRUE
)
"""
