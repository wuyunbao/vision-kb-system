-- 视觉小百科 1.0 | PostgreSQL 16 | 在空的 vision 命名空间执行一次
-- 部署失败整批回滚。已有同名 schema 时主动报错，避免覆盖或掩盖结构差异。
BEGIN;
CREATE SCHEMA vision;
REVOKE ALL ON SCHEMA vision FROM PUBLIC;
SET LOCAL search_path = vision, pg_catalog;
CREATE DOMAIN code AS text CHECK (VALUE = btrim(VALUE) AND length(VALUE) BETWEEN 1 AND 256);
CREATE DOMAIN review_state AS text CHECK (VALUE IN ('pending','approved','rejected','retired'));
CREATE DOMAIN pos AS numeric CHECK (VALUE > 0 AND VALUE < 'Infinity'::numeric);
CREATE DOMAIN amount AS numeric CHECK (VALUE >= 0 AND VALUE < 'Infinity'::numeric);
CREATE DOMAIN sha256_hex AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');

-- 01 数据来源与字典。所有业务 ID 都由上游提供，避免依赖自增顺序。
CREATE TABLE import_batch (
 batch_id code PRIMARY KEY, source_version code NOT NULL, pipeline_version code NOT NULL,
 manifest_sha256 sha256_hex, note text, loaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE brand (
 brand_id code PRIMARY KEY, name_zh code NOT NULL UNIQUE, name_en code NOT NULL UNIQUE
);
CREATE TABLE category (
 category_id code PRIMARY KEY, family code NOT NULL, name_zh code NOT NULL,
 CHECK (family IN ('camera','camera3d','lens','light','controller','reader','accessory')),
 UNIQUE (category_id,family)
);
CREATE TABLE alias (
 alias_id code PRIMARY KEY, kind code NOT NULL, alias_text code NOT NULL, canonical_text code NOT NULL,
 brand_id code REFERENCES brand, category_id code REFERENCES category, evidence text NOT NULL,
 CHECK (kind IN ('brand','category','interface','term','enum')),
 CHECK (kind <> 'brand' OR brand_id IS NOT NULL),
 CHECK (kind <> 'category' OR category_id IS NOT NULL)
);
CREATE INDEX alias_lookup ON alias(lower(alias_text),kind);
CREATE TABLE field_dictionary (
 source_table code NOT NULL, source_field code NOT NULL, category_id code NOT NULL REFERENCES category,
 label_zh text NOT NULL, targets jsonb NOT NULL, data_type code NOT NULL, unit text,
 enum_values jsonb, parse_rule text NOT NULL, nonempty_count integer, issue_count integer,
 PRIMARY KEY (source_table,source_field),
 CHECK (jsonb_typeof(targets)='array' AND jsonb_array_length(targets)>0),
 CHECK (nonempty_count>=0 AND issue_count>=0)
);
CREATE TABLE product (
 product_id code PRIMARY KEY, category_id code NOT NULL, family code NOT NULL,
 brand_id code NOT NULL REFERENCES brand, model_raw code NOT NULL, model_search code NOT NULL,
 series text, model_kind code NOT NULL, description text,
 FOREIGN KEY (category_id,family) REFERENCES category(category_id,family),
 UNIQUE (category_id,brand_id,model_raw), UNIQUE (product_id,family),
 CHECK (model_kind IN ('exact','series','custom','combined','unknown'))
);
CREATE INDEX product_search ON product(model_search text_pattern_ops);
CREATE INDEX product_brand ON product(brand_id,category_id);
CREATE TABLE variant (
 variant_id code PRIMARY KEY, product_id code NOT NULL, family code NOT NULL,
 variant_key code NOT NULL, attributes jsonb NOT NULL, status review_state NOT NULL,
 is_orderable boolean NOT NULL, batch_id code NOT NULL REFERENCES import_batch,
 FOREIGN KEY (product_id,family) REFERENCES product(product_id,family),
 UNIQUE (product_id,variant_key), UNIQUE (variant_id,family),
 CHECK (jsonb_typeof(attributes)='object'),
 CHECK (NOT is_orderable OR status='approved')
);
CREATE TABLE source_row (
 batch_id code NOT NULL REFERENCES import_batch, source_table code NOT NULL,
 source_path text NOT NULL, file_sha256 sha256_hex NOT NULL, record_no integer NOT NULL,
 physical_line integer, raw_data jsonb NOT NULL, disposition code NOT NULL,
 variant_id code REFERENCES variant, reason text,
 PRIMARY KEY (batch_id,source_table,record_no),
 CHECK (record_no>0 AND physical_line>0 AND jsonb_typeof(raw_data)='object'),
 CHECK (disposition IN ('mapped','duplicate','review','quarantined')),
 CHECK (CASE WHEN disposition IN ('mapped','duplicate') THEN variant_id IS NOT NULL
             ELSE nullif(btrim(reason),'') IS NOT NULL END)
);
CREATE INDEX source_variant ON source_row(variant_id);
CREATE TABLE data_issue (
 issue_id code PRIMARY KEY, batch_id code NOT NULL REFERENCES import_batch,
 source_path text NOT NULL, locator text NOT NULL, variant_id code REFERENCES variant,
 source_field text, raw_value text, issue_type code NOT NULL, severity code NOT NULL,
 reason text NOT NULL, impact text, suggested_action text, owner_ref text, status code NOT NULL,
 CHECK (severity IN ('info','warning','error')), CHECK (status IN ('open','resolved','accepted'))
);
CREATE INDEX open_issue ON data_issue(batch_id,issue_type) WHERE status='open';

-- 02 规格。公共表放实体外形与供电；分类表只存已核实、可直接比较的值。
CREATE TABLE spec_common (
 variant_id code PRIMARY KEY REFERENCES variant, length_mm pos, width_mm pos, height_mm pos,
 weight_g amount, power_w amount, voltage_v pos, current_a amount, supply_text text,
 temperature_min_c numeric, temperature_max_c numeric, ip_rating text, extra jsonb,
 CHECK (temperature_min_c<=temperature_max_c), CHECK (jsonb_typeof(extra)='object')
);
CREATE TABLE variant_interface (
 variant_id code NOT NULL REFERENCES variant, kind code NOT NULL, interface_code code NOT NULL,
 port_count integer, details jsonb, PRIMARY KEY (variant_id,kind,interface_code),
 CHECK (port_count>0), CHECK (kind IN ('mount','data','thread','trigger','power','light','control','communication','other'))
);
CREATE INDEX interface_lookup ON variant_interface(kind,interface_code,variant_id);
CREATE TABLE spec_camera (
 variant_id code PRIMARY KEY, family text GENERATED ALWAYS AS ('camera') STORED,
 width_px integer, height_px integer, pixel_um pos, sensor_format text, sensor_model text,
 sensor_type text, sensor_width_mm pos, sensor_height_mm pos, fps pos, line_rate_hz pos,
 shutter text, bit_depth integer, exposure_min_us amount, exposure_max_us amount,
 color text, trigger_mode text, bandwidth_mbps pos, spectral_min_nm pos, spectral_max_nm pos,
 measure_min_c numeric, measure_max_c numeric, temperature_accuracy_c amount,
 cpu text, memory_text text, os_name text, algorithms text, software text,
 FOREIGN KEY (variant_id,family) REFERENCES variant(variant_id,family),
 CHECK (width_px>0 AND height_px>0 AND bit_depth>0),
 CHECK (exposure_min_us<=exposure_max_us AND spectral_min_nm<=spectral_max_nm AND measure_min_c<=measure_max_c)
);
CREATE INDEX camera_filter ON spec_camera(width_px,height_px,fps);
CREATE TABLE spec_camera3d (
 variant_id code PRIMARY KEY, family text GENERATED ALWAYS AS ('camera3d') STORED,
 principle text, near_width_mm pos, near_height_mm pos, mid_width_mm pos, mid_height_mm pos,
 far_width_mm pos, far_height_mm pos, center_distance_mm pos, range_min_mm amount, range_max_mm pos,
 depth_range_mm pos, x_resolution_mm pos, y_resolution_mm pos, z_resolution_mm pos,
 accuracy_mm amount, z_accuracy_mm amount, test_distance_mm pos,
 line_rate_min_hz amount, line_rate_max_hz pos, capture_min_us amount, capture_max_us amount,
 depth_width_px integer, depth_height_px integer, rgb_width_px integer, rgb_height_px integer,
 laser_type text, wavelength_nm pos, laser_class text,
 FOREIGN KEY (variant_id,family) REFERENCES variant(variant_id,family),
 CHECK (range_min_mm<=range_max_mm AND line_rate_min_hz<=line_rate_max_hz AND capture_min_us<=capture_max_us),
 CHECK (depth_width_px>0 AND depth_height_px>0 AND rgb_width_px>0 AND rgb_height_px>0)
);
CREATE TABLE spec_lens (
 variant_id code PRIMARY KEY, family text GENERATED ALWAYS AS ('lens') STORED,
 focal_min_mm pos, focal_max_mm pos, aperture_min pos, aperture_max pos, sensor_format text,
 image_circle_mm pos, resolution_mp pos, resolution_lp_mm pos, wd_min_mm amount, wd_max_mm pos,
 magnification_min pos, magnification_max pos, distortion_pct numeric, telecentricity_deg amount,
 fov_width_mm pos, fov_height_mm pos, dof_min_mm amount, dof_max_mm amount, light_type text,
 FOREIGN KEY (variant_id,family) REFERENCES variant(variant_id,family),
 CHECK (focal_min_mm<=focal_max_mm AND aperture_min<=aperture_max AND wd_min_mm<=wd_max_mm
 AND magnification_min<=magnification_max AND dof_min_mm<=dof_max_mm)
);
CREATE INDEX lens_filter ON spec_lens(focal_min_mm,wd_min_mm,wd_max_mm);
CREATE TABLE spec_light (
 variant_id code PRIMARY KEY, family text GENERATED ALWAYS AS ('light') STORED,
 color text, wavelength_nm pos, angle_deg numeric, total_length_mm pos, active_length_mm pos,
 active_width_mm pos, outer_diameter_mm pos, inner_diameter_mm amount, outer_radius_mm pos,
 inner_radius_mm amount, optical_path text, center_hole_mm amount, has_hole boolean,
 is_parallel boolean, channels integer, connector text, terminal text, controller_raw text,
 FOREIGN KEY (variant_id,family) REFERENCES variant(variant_id,family),
 CHECK (channels>0 AND inner_diameter_mm<=outer_diameter_mm AND inner_radius_mm<=outer_radius_mm),
 CHECK (has_hole IS NOT TRUE OR is_parallel IS NOT TRUE)
);
CREATE INDEX light_filter ON spec_light(color,active_length_mm);
CREATE TABLE spec_controller (
 variant_id code PRIMARY KEY, family text GENERATED ALWAYS AS ('controller') STORED,
 controller_type text, driver_mode text, channels integer, pwm_hz pos, control_type text,
 total_output_w pos, channel_output_w pos, output_v pos, total_output_a pos, channel_output_a pos,
 input_min_v pos, input_max_v pos, trigger_mode text, external_trigger boolean,
 delay_us amount, delay_op text, line_rate_hz pos, pulse_width_us pos, communication text,
 suitable_light text, FOREIGN KEY (variant_id,family) REFERENCES variant(variant_id,family),
 CHECK (channels>0 AND channel_output_w<=total_output_w AND input_min_v<=input_max_v),
 CHECK ((delay_us IS NULL)=(delay_op IS NULL) AND delay_op IN ('=','<','<=','>','>='))
);
CREATE TABLE spec_reader (
 variant_id code PRIMARY KEY, family text GENERATED ALWAYS AS ('reader') STORED,
 width_px integer, height_px integer, fps pos, reads_per_s pos, move_mm_s amount,
 focal_mm pos, sensor_format text, focus_method text, wd_min_mm amount, wd_max_mm pos,
 near_width_mm pos, near_height_mm pos, far_width_mm pos, far_height_mm pos,
 symbologies jsonb, communication text, line_rate_hz pos,
 FOREIGN KEY (variant_id,family) REFERENCES variant(variant_id,family),
 CHECK (width_px>0 AND height_px>0 AND wd_min_mm<=wd_max_mm AND jsonb_typeof(symbologies)='array')
);
-- 拆分值、限定条件、未能安全转换的参数与来源一一对应。数组、多维值亦可保存在 normalized 中。
CREATE TABLE spec_value (
 batch_id code NOT NULL, source_table code NOT NULL, record_no integer NOT NULL,
 source_field code NOT NULL, target_key code NOT NULL, raw_value text, normalized jsonb,
 value_num numeric, min_num numeric, max_num numeric, comparator text, unit text,
 conditions jsonb, status code NOT NULL, reason text,
 PRIMARY KEY (batch_id,source_table,record_no,source_field,target_key),
 FOREIGN KEY (batch_id,source_table,record_no) REFERENCES source_row,
 FOREIGN KEY (source_table,source_field) REFERENCES field_dictionary,
 CHECK (status IN ('ok','missing','suspect','conflict','raw_only')),
 CHECK (status='ok' OR (reason IS NOT NULL AND num_nonnulls(value_num,min_num,max_num,normalized)=0)),
 CHECK (status<>'ok' OR num_nonnulls(value_num,min_num,max_num,normalized)>0),
 CHECK (min_num<=max_num AND comparator IN ('=','<','>','<=','>=','range','in'))
);
CREATE INDEX spec_value_filter ON spec_value(target_key,unit,value_num) WHERE status='ok';

-- 03 配套候选与审核规则分离。同一目标允许不同场景和排除条款。
CREATE TABLE accessory_relation (
 relation_id code PRIMARY KEY, source_variant_id code NOT NULL REFERENCES variant,
 relation_type code NOT NULL, target_level code NOT NULL, target_raw text NOT NULL,
 target_product_id code REFERENCES product, target_variant_id code REFERENCES variant,
 conditions jsonb, exclusions jsonb, match_status code NOT NULL, evidence text NOT NULL,
 status review_state NOT NULL, batch_id code NOT NULL REFERENCES import_batch,
 CHECK (target_level IN ('interface','series','model','variant','category')),
 CHECK (match_status IN ('candidate','exact','series','excluded','missing','verified')),
 CHECK (target_variant_id IS NULL OR target_level='variant'),
 CHECK (target_product_id IS NULL OR target_level='model'),
 CHECK (match_status<>'verified' OR (target_variant_id IS NOT NULL AND status='approved')),
 CHECK (match_status<>'exact' OR num_nonnulls(target_product_id,target_variant_id)=1),
 CHECK (source_variant_id IS DISTINCT FROM target_variant_id)
);
CREATE INDEX accessory_from ON accessory_relation(source_variant_id,relation_type,match_status);
CREATE INDEX accessory_to ON accessory_relation(target_variant_id);
CREATE TABLE compatibility_rule (
 rule_id code NOT NULL, version code NOT NULL, rule_type code NOT NULL, subject_type code NOT NULL,
 object_type code NOT NULL, scenario text, lhs text, operator text, rhs text, threshold numeric, unit text,
 conditions jsonb, missing_action code NOT NULL, description text NOT NULL, evidence text NOT NULL,
 status review_state NOT NULL, reviewed_by text, reviewed_at timestamptz,
 PRIMARY KEY (rule_id,version), CHECK (rule_type IN ('hard','soft','exclusive','pending','technical')),
 CHECK (missing_action IN ('review','block','warn','skip')),
 CHECK (status<>'approved' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND rule_type<>'pending'))
);
CREATE UNIQUE INDEX one_live_rule ON compatibility_rule(rule_id) WHERE status='approved';

-- 04 资料与图片。原始地址受限，发布只读展示视图。
CREATE TABLE asset (
 asset_id code PRIMARY KEY, batch_id code NOT NULL REFERENCES import_batch,
 original_path text NOT NULL, storage_key text, sha256 sha256_hex, format text,
 width_px integer, height_px integer, purpose code NOT NULL, quality code NOT NULL,
 decoded boolean NOT NULL, displayable boolean NOT NULL, status review_state NOT NULL,
 CHECK (width_px>0 AND height_px>0),
 CHECK (quality IN ('ok','low_res','undecodable','missing','external','orphan','review')),
 CHECK (storage_key IS NULL OR (storage_key !~ '(^/|://|(^|/)\.\.(/|$))' AND btrim(storage_key)<>'')),
 CHECK (NOT displayable OR (status='approved' AND quality='ok' AND decoded AND storage_key IS NOT NULL
 AND sha256 IS NOT NULL AND width_px IS NOT NULL AND height_px IS NOT NULL
 AND (purpose<>'dimension' OR width_px>=400)))
);
CREATE INDEX asset_hash ON asset(sha256);
CREATE TABLE variant_asset (
 variant_id code NOT NULL REFERENCES variant, asset_id code NOT NULL REFERENCES asset,
 evidence text NOT NULL, is_shared boolean NOT NULL, conflict_note text, status review_state NOT NULL,
 PRIMARY KEY (variant_id,asset_id)
);
CREATE INDEX asset_reverse ON variant_asset(asset_id);
CREATE TABLE document (
 document_id code PRIMARY KEY, batch_id code NOT NULL REFERENCES import_batch, title text NOT NULL,
 doc_type code NOT NULL, source_path text NOT NULL, sha256 sha256_hex, version text, language text,
 brand_id code REFERENCES brand, category_id code REFERENCES category, series text, model_scope text,
 intents jsonb, page_count integer, text_quality code NOT NULL, image_status code NOT NULL,
 is_current boolean, redacted boolean NOT NULL, status review_state NOT NULL,
 CHECK (page_count>0 AND jsonb_typeof(intents)='array')
);
CREATE INDEX document_lookup ON document(brand_id,category_id,doc_type);
CREATE TABLE document_product (
 link_id code PRIMARY KEY, document_id code NOT NULL REFERENCES document,
 product_id code REFERENCES product, category_id code REFERENCES category, series text,
 evidence text NOT NULL, confidence numeric, status review_state NOT NULL,
 CHECK (num_nonnulls(product_id,category_id,series)=1 AND confidence BETWEEN 0 AND 1)
);
CREATE INDEX doc_product_link ON document_product(product_id,document_id);
CREATE TABLE chunk (
 chunk_id code PRIMARY KEY, document_id code NOT NULL REFERENCES document, seq integer NOT NULL,
 kind code NOT NULL, section_path text, page_from integer, page_to integer, anchor text,
 body text NOT NULL, question text, answer text, table_header jsonb, metadata jsonb,
 evidence text, redacted boolean NOT NULL, status review_state NOT NULL,
 UNIQUE (document_id,seq), CHECK (seq>0 AND page_from>0 AND page_to>=page_from),
 CHECK (page_from IS NOT NULL OR nullif(btrim(anchor),'') IS NOT NULL),
 CHECK (page_to IS NULL OR page_from IS NOT NULL),
 CHECK (kind<>'faq' OR (question IS NOT NULL AND answer IS NOT NULL))
);
CREATE TABLE asset_chunk (
 asset_id code NOT NULL REFERENCES asset, chunk_id code NOT NULL REFERENCES chunk,
 caption text, context_text text, locator text NOT NULL, annotations jsonb,
 status review_state NOT NULL, PRIMARY KEY (asset_id,chunk_id)
);
CREATE INDEX chunk_assets ON asset_chunk(chunk_id);

-- 05 case 是 SQL 关键字，物理表用 solution_case。跨任务共用时一条 BOM 对应多个任务。
CREATE TABLE solution_case (
 case_id code PRIMARY KEY, document_id code NOT NULL REFERENCES document, locator text NOT NULL,
 source_kind code NOT NULL, title text NOT NULL, industry text, workpiece text, material text,
 surface text, environment text, requirements jsonb, architecture text, workflow jsonb,
 outcome text, limitations text, redacted boolean NOT NULL, status review_state NOT NULL,
 CHECK (source_kind IN ('industry','implemented','ai_example','qa_example','other'))
);
CREATE TABLE case_task (
 task_id code PRIMARY KEY, case_id code NOT NULL REFERENCES solution_case,
 task_type code NOT NULL, original_name text NOT NULL, station text, view_direction text,
 inspection_area text, feature text, feature_mm pos, accuracy_mm amount, tolerance_mm amount,
 fov_width_mm pos, fov_height_mm pos, wd_mm amount, speed_mm_s amount, cycle_s pos,
 imaging_mode text, camera_count integer, lighting_direction text, algorithm_steps jsonb,
 conditions jsonb, evidence text NOT NULL, UNIQUE (case_id,task_id),
 CHECK (task_type IN ('detection','positioning','recognition','unknown') AND camera_count>0)
);
CREATE INDEX task_lookup ON case_task(task_type,imaging_mode);
CREATE TABLE case_bom (
 bom_id code PRIMARY KEY, case_id code NOT NULL REFERENCES solution_case, line_no integer NOT NULL,
 component text NOT NULL, category_id code REFERENCES category, brand_raw text, model_raw text,
 variant_id code REFERENCES variant, match_status code NOT NULL, qty pos, unit text,
 share_key code, optional boolean, key_specs jsonb, evidence text NOT NULL, check_result text, risk text,
 UNIQUE (case_id,line_no), UNIQUE (case_id,bom_id), UNIQUE (case_id,share_key),
 CHECK (line_no>0 AND match_status IN ('matched','unresolved','missing','unneeded')),
 CHECK ((match_status='matched')=(variant_id IS NOT NULL)),
 CHECK (match_status<>'unneeded' OR qty IS NULL)
);
CREATE TABLE case_bom_task (
 case_id code NOT NULL, bom_id code NOT NULL, task_id code NOT NULL,
 PRIMARY KEY (bom_id,task_id), FOREIGN KEY (case_id,bom_id) REFERENCES case_bom(case_id,bom_id),
 FOREIGN KEY (case_id,task_id) REFERENCES case_task(case_id,task_id)
);
CREATE TABLE case_asset (
 link_id code PRIMARY KEY, case_id code NOT NULL REFERENCES solution_case, task_id code,
 asset_id code NOT NULL REFERENCES asset, caption text, locator text NOT NULL, status review_state NOT NULL,
 FOREIGN KEY (case_id,task_id) REFERENCES case_task(case_id,task_id)
);

-- 06 报价数据。只导入客户确认的报价和计价口径，同一报价版本内以数量段与日期段限定。
CREATE TABLE pricing_rule (
 pricing_rule_id code PRIMARY KEY, version code NOT NULL, description text NOT NULL,
 parameters jsonb NOT NULL, evidence text NOT NULL, status review_state NOT NULL,
 approved_by text, approved_at timestamptz,
 CHECK (status<>'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE TABLE product_price (
 price_id code PRIMARY KEY, variant_id code NOT NULL REFERENCES variant, customer_ref code NOT NULL,
 customer_sku text, price_version code NOT NULL, unit code NOT NULL, currency text NOT NULL,
 tax_included boolean NOT NULL, tax_rate numeric, unit_price amount NOT NULL,
 min_qty integer NOT NULL, max_qty integer, pricing_rule_id code REFERENCES pricing_rule,
 valid_from date NOT NULL, valid_to date, evidence text NOT NULL, status review_state NOT NULL,
 approved_by text, approved_at timestamptz,
 UNIQUE (variant_id,customer_ref,price_version,unit,currency,tax_included,min_qty,valid_from),
 CHECK (currency ~ '^[A-Z]{3}$' AND tax_rate BETWEEN 0 AND 1 AND min_qty>0 AND min_qty<=max_qty),
 CHECK (valid_from<=valid_to),
 CHECK (status<>'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE INDEX price_lookup ON product_price(customer_ref,variant_id,price_version,valid_from) WHERE status='approved';

-- 07 以下仅供业务系统运行时写入，禁止将范例充当线上记录。
CREATE TABLE generation_record (
 generation_id code PRIMARY KEY, request_id code NOT NULL, revision integer NOT NULL CHECK (revision>0),
 actor_ref code NOT NULL, input_snapshot jsonb NOT NULL, tasks_snapshot jsonb, bom_snapshot jsonb,
 evidence_snapshot jsonb, calculation_snapshot jsonb, formula_version text, rule_version text,
 result_snapshot jsonb, submitted_at timestamptz NOT NULL DEFAULT now(), preview_at timestamptz,
 finished_at timestamptz, state code NOT NULL, error_summary text,
 UNIQUE (request_id,revision),
 CHECK (state IN ('queued','running','done','failed','cancelled')),
 CHECK ((state IN ('done','failed','cancelled'))=(finished_at IS NOT NULL)),
 CHECK (preview_at>=submitted_at AND finished_at>=submitted_at AND finished_at>=preview_at)
);
CREATE INDEX generation_user ON generation_record(actor_ref,submitted_at DESC);
CREATE TABLE quote_snapshot (
 generation_id code PRIMARY KEY REFERENCES generation_record, price_version text, currency text,
 quote_status code NOT NULL, total amount, lines jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 CHECK (quote_status IN ('complete','partial','unpriced')),
 CHECK ((quote_status='complete')=(total IS NOT NULL)),
 CHECK (quote_status<>'complete' OR (currency IS NOT NULL AND price_version IS NOT NULL)),
 CHECK (jsonb_typeof(lines)='array')
);
CREATE TABLE feedback_record (
 feedback_id code PRIMARY KEY, generation_id code NOT NULL REFERENCES generation_record,
 reporter_ref code NOT NULL, issue_type code NOT NULL, comment_text text NOT NULL, root_cause text,
 recommendation text, status review_state NOT NULL, reviewed_by text, reviewed_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK (status<>'approved' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
);
CREATE INDEX feedback_generation ON feedback_record(generation_id);
CREATE TABLE audit_log (
 event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor_ref code NOT NULL,
 object_type code NOT NULL, object_key text NOT NULL, action code NOT NULL, reason text,
 before_data jsonb, after_data jsonb, batch_id code REFERENCES import_batch,
 feedback_id code REFERENCES feedback_record, occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_object ON audit_log(object_type,object_key,occurred_at DESC);

-- 08 明确发布范围。只授权业务所需视图，原始地址、报价及历史快照均不随视图公开。
CREATE VIEW v_catalog AS
 SELECT v.variant_id,p.product_id,p.category_id,p.family,b.brand_id,b.name_zh,b.name_en,
        p.model_raw,p.model_search,p.series,p.description,v.variant_key,v.attributes
 FROM variant v JOIN product p USING(product_id) JOIN brand b USING(brand_id)
 WHERE v.status='approved' AND v.is_orderable AND p.model_kind='exact';
CREATE VIEW v_dimensions AS
 SELECT va.variant_id,a.asset_id,a.storage_key,a.width_px,a.height_px,va.is_shared,
 CASE WHEN va.is_shared THEN '系列通用示意，尺寸以参数表为准' END AS notice
 FROM variant_asset va JOIN asset a USING(asset_id) JOIN v_catalog c USING(variant_id)
 WHERE va.status='approved' AND va.conflict_note IS NULL AND a.displayable AND a.purpose='dimension';
CREATE VIEW v_chunks AS
 SELECT d.document_id,d.title,d.doc_type,d.version,d.brand_id,d.category_id,d.intents,
 c.chunk_id,c.seq,c.kind,c.section_path,c.page_from,c.page_to,c.body,c.question,c.answer
 FROM document d JOIN chunk c USING(document_id)
 WHERE d.status='approved' AND d.redacted AND d.is_current IS TRUE AND d.doc_type<>'evaluation'
 AND c.status='approved' AND c.redacted;
CREATE VIEW v_chunk_images AS
 SELECT ac.chunk_id,a.asset_id,a.purpose,a.storage_key,ac.caption
 FROM asset_chunk ac JOIN asset a USING(asset_id) JOIN v_chunks c USING(chunk_id)
 WHERE ac.status='approved' AND a.displayable;
CREATE VIEW v_cases AS
 SELECT s.case_id,s.title,s.source_kind,s.industry,s.workpiece,s.material,s.surface,
        s.environment,s.requirements,s.architecture,s.workflow,s.outcome,s.limitations
 FROM solution_case s JOIN document d USING(document_id)
 WHERE s.redacted AND s.status='approved' AND d.redacted AND d.status='approved'
 AND d.is_current IS TRUE AND d.doc_type<>'evaluation';
CREATE VIEW v_case_images AS
 SELECT ca.case_id,ca.task_id,ca.asset_id,a.storage_key,a.purpose,ca.caption
 FROM case_asset ca JOIN v_cases s USING(case_id) JOIN asset a USING(asset_id)
 WHERE ca.status='approved' AND a.displayable;
CREATE VIEW v_verified_accessories AS
 SELECT r.relation_id,r.source_variant_id,r.target_variant_id,r.relation_type,r.conditions,r.exclusions
 FROM accessory_relation r JOIN v_catalog s ON s.variant_id=r.source_variant_id
 JOIN v_catalog t ON t.variant_id=r.target_variant_id
 WHERE r.status='approved' AND r.match_status='verified';
CREATE VIEW v_active_rules AS
 SELECT rule_id,version,rule_type,subject_type,object_type,scenario,lhs,operator,rhs,threshold,unit,
 conditions,missing_action,description FROM compatibility_rule
 WHERE status='approved' AND rule_type IN ('hard','soft','exclusive');
CREATE VIEW v_price_conflicts AS
 SELECT a.price_id AS first_id,b.price_id AS second_id
 FROM product_price a JOIN product_price b ON a.price_id<b.price_id AND a.variant_id=b.variant_id
 AND a.customer_ref=b.customer_ref AND a.price_version=b.price_version AND a.unit=b.unit
 AND a.currency=b.currency AND a.tax_included=b.tax_included
 WHERE a.status='approved' AND b.status='approved'
 AND daterange(a.valid_from,a.valid_to,'[]') && daterange(b.valid_from,b.valid_to,'[]')
 AND int8range(a.min_qty,a.max_qty,'[]') && int8range(b.min_qty,b.max_qty,'[]');
CREATE VIEW v_quote_prices AS
 SELECT p.* FROM product_price p JOIN v_catalog c USING(variant_id)
 LEFT JOIN pricing_rule r USING(pricing_rule_id)
 WHERE p.status='approved' AND (p.pricing_rule_id IS NULL OR r.status='approved')
 AND NOT EXISTS (SELECT FROM v_price_conflicts x WHERE p.price_id IN (x.first_id,x.second_id));
REVOKE ALL ON ALL TABLES IN SCHEMA vision FROM PUBLIC;
COMMENT ON TABLE import_batch IS '导入批次和处理程序版本';
COMMENT ON TABLE brand IS '品牌标准名称';
COMMENT ON TABLE category IS '源表品类与规格表分组';
COMMENT ON TABLE alias IS '品牌、品类、术语和接口别名';
COMMENT ON TABLE field_dictionary IS '来源表字段定义及去向，可一对多';
COMMENT ON TABLE product IS '品牌品类下的原始型号';
COMMENT ON TABLE variant IS '可区分的产品规格，使用稳定 ID';
COMMENT ON TABLE source_row IS '逐条原始 CSV 记录和处理去向';
COMMENT ON TABLE data_issue IS '待核实问题及其影响';
COMMENT ON TABLE spec_common IS '通用外形、电气与环境参数';
COMMENT ON TABLE variant_interface IS '每种接口一行';
COMMENT ON TABLE spec_camera IS '面阵、线阵、智能、近红外与测温相机';
COMMENT ON TABLE spec_camera3d IS '3D 线激光及结构光相机';
COMMENT ON TABLE spec_lens IS '普通、线扫、微距及远心镜头';
COMMENT ON TABLE spec_light IS '光源几何、颜色、孔位与配套提示';
COMMENT ON TABLE spec_controller IS '光源与线扫控制器';
COMMENT ON TABLE spec_reader IS '读码器能力、码制及视场';
COMMENT ON TABLE spec_value IS '源字段拆分、数值限定与证据';
COMMENT ON TABLE accessory_relation IS '有方向的配件候选、排除或验证关系';
COMMENT ON TABLE compatibility_rule IS '分版本的兼容、互斥规则';
COMMENT ON TABLE asset IS '原图、缺失图片和外链占位';
COMMENT ON TABLE variant_asset IS '规格到图片的多对多关联';
COMMENT ON TABLE document IS '版本化资料与检索范围';
COMMENT ON TABLE document_product IS '文档关联到单个型号、系列或品类';
COMMENT ON TABLE chunk IS '可定位的文本切片、表格或 FAQ';
COMMENT ON TABLE asset_chunk IS '图文绑定、图题与标注';
COMMENT ON TABLE solution_case IS '历史案例及工件情况';
COMMENT ON TABLE case_task IS '单一工位任务及约束';
COMMENT ON TABLE case_bom IS '案例中的物理配置行';
COMMENT ON TABLE case_bom_task IS '一个配置行关联一个或多个任务';
COMMENT ON TABLE case_asset IS '案例或任务中的图像';
COMMENT ON TABLE pricing_rule IS '客户计价规则及审批';
COMMENT ON TABLE product_price IS '具体规格的分段报价及审批';
COMMENT ON TABLE generation_record IS '线上请求、版本和关键结果快照';
COMMENT ON TABLE quote_snapshot IS '受限的报价历史快照';
COMMENT ON TABLE feedback_record IS '问题标注、归因和审核';
COMMENT ON TABLE audit_log IS '应用记录的变更前后值及操作者';
COMMENT ON SCHEMA vision IS '视觉小百科 schema v1.0。清洗交付规范见 contract.json 与 README.md';
COMMIT;
