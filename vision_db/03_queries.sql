-- 后端查询示例。参数改为应用绑定值，数据库连接由服务管理。
BEGIN READ ONLY;
SET LOCAL search_path=vision,pg_catalog;

-- 按规格取参数和图示。未匹配到图仍返回产品。
SELECT c.variant_id,c.name_zh,c.model_raw,a.width_px,a.height_px,a.pixel_um,a.fps,
       d.storage_key,d.notice
FROM v_catalog c JOIN spec_camera a USING(variant_id)
LEFT JOIN v_dimensions d USING(variant_id)
WHERE a.width_px>=2000 AND a.height_px>=1500 ORDER BY a.fps DESC NULLS LAST,c.variant_id;

-- 相同镜头口只产生候选，仍需规则及公式校核。
SELECT DISTINCT lens.variant_id,lens.model_raw,l.wd_min_mm,l.wd_max_mm
FROM v_catalog cam JOIN variant_interface a ON a.variant_id=cam.variant_id AND a.kind='mount'
JOIN variant_interface b ON b.kind='mount' AND b.interface_code=a.interface_code
JOIN v_catalog lens ON lens.variant_id=b.variant_id JOIN spec_lens l ON l.variant_id=lens.variant_id
WHERE cam.variant_id='camera' AND 100 BETWEEN l.wd_min_mm AND l.wd_max_mm;

-- 配置清单按物理行取数量，共用设备不按任务数重复计价。
SELECT b.bom_id,b.component,b.qty,b.unit,b.match_status,b.variant_id,
       array_agg(bt.task_id ORDER BY bt.task_id) FILTER (WHERE bt.task_id IS NOT NULL) AS task_ids
FROM case_bom b LEFT JOIN case_bom_task bt USING(bom_id,case_id)
WHERE b.case_id='c' GROUP BY b.bom_id ORDER BY b.line_no;

-- 仅计价后端。未命中时金额为 NULL。此处计算折扣前同币种同税口径总额，不返回单价。
WITH request(variant_id,qty,unit) AS (VALUES ('camera'::text,1,'台'::text),('lens',1,'台')),
demand AS (SELECT variant_id,unit,sum(qty) AS qty FROM request GROUP BY variant_id,unit)
SELECT count(*) FILTER(WHERE p.price_id IS NULL) AS missing_items,
 CASE WHEN count(*)=count(p.price_id) THEN sum(d.qty*p.unit_price) END AS subtotal
FROM demand d LEFT JOIN v_quote_prices p ON d.variant_id=p.variant_id AND p.unit=d.unit
 AND p.customer_ref='test' AND p.price_version='demo' AND p.currency='CNY' AND p.tax_included
 AND d.qty>=p.min_qty AND (p.max_qty IS NULL OR d.qty<=p.max_qty)
 AND p.valid_from<=current_date AND (p.valid_to IS NULL OR current_date<=p.valid_to);
COMMIT;
