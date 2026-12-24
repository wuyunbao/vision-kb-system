-- 只读验收。历史批次并存时按 batch_id 分开核对，避免累计误算。
BEGIN READ ONLY;
SET LOCAL search_path = vision, pg_catalog;
SELECT batch_id,count(*) AS raw_rows,count(DISTINCT source_table) AS tables,
 count(DISTINCT raw_data->>'brand') AS brands,
 count(*) FILTER(WHERE disposition='mapped') AS mapped,
 count(*) FILTER(WHERE disposition='duplicate') AS duplicate_rows,
 count(*) FILTER(WHERE disposition IN ('review','quarantined')) AS pending_rows
FROM source_row GROUP BY batch_id;

-- 按源表核对原始行和品牌型号组合。基线来自交接单。
SELECT batch_id,source_table,count(*) AS rows,
 count(DISTINCT (raw_data->>'brand',raw_data->>'productmodel')) AS model_groups,
 count(DISTINCT variant_id) AS linked_variants
FROM source_row GROUP BY batch_id,source_table ORDER BY batch_id,source_table;
WITH fields AS (
 SELECT DISTINCT batch_id,source_table,k AS source_field
 FROM source_row CROSS JOIN LATERAL jsonb_object_keys(raw_data) AS keys(k)
)
SELECT batch_id,count(*) AS source_fields,count(d.source_field) AS documented,
 count(*)-count(d.source_field) AS missing_dictionary
FROM fields LEFT JOIN field_dictionary d USING(source_table,source_field) GROUP BY batch_id;

-- 发现字典未覆盖的非空原值，或已映射规格没有任何参数记录。
SELECT s.batch_id,s.source_table,kv.key,count(*) AS missing_lineage
FROM source_row s CROSS JOIN LATERAL jsonb_each_text(s.raw_data) kv
LEFT JOIN field_dictionary d ON d.source_table=s.source_table AND d.source_field=kv.key
WHERE s.disposition='mapped' AND nullif(btrim(kv.value),'') IS NOT NULL
AND d.source_table IS NULL GROUP BY s.batch_id,s.source_table,kv.key;
SELECT v.family,count(*) AS missing_spec
FROM variant v LEFT JOIN spec_common sc USING(variant_id)
LEFT JOIN spec_camera a USING(variant_id) LEFT JOIN spec_camera3d b USING(variant_id)
LEFT JOIN spec_light l USING(variant_id) LEFT JOIN spec_lens n USING(variant_id)
LEFT JOIN spec_reader r USING(variant_id) LEFT JOIN spec_controller k USING(variant_id)
WHERE sc.variant_id IS NULL OR (v.family<>'accessory' AND
 num_nonnulls(a.variant_id,b.variant_id,l.variant_id,n.variant_id,r.variant_id,k.variant_id)<>1)
GROUP BY v.family;

SELECT quality,purpose,count(*),count(*) FILTER (WHERE displayable) AS publishable
 FROM asset GROUP BY quality,purpose;
SELECT a.asset_id FROM asset a WHERE a.purpose='dimension' AND a.displayable
 AND NOT EXISTS (SELECT FROM variant_asset va WHERE va.asset_id=a.asset_id AND va.status='approved');
SELECT d.doc_type,count(DISTINCT d.document_id) AS documents,count(c.chunk_id) AS chunks
 FROM document d LEFT JOIN chunk c USING(document_id) GROUP BY d.doc_type;
SELECT s.source_kind,b.match_status,count(*) AS bom_rows FROM solution_case s
 JOIN case_bom b USING(case_id) GROUP BY s.source_kind,b.match_status;
SELECT * FROM v_price_conflicts;
SELECT status,severity,issue_type,count(*) FROM data_issue GROUP BY status,severity,issue_type;
COMMIT;
