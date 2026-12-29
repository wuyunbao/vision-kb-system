-- 依赖 config/init.sql 和 vision_db/01_schema.sql，允许重复安装。
BEGIN;
SET LOCAL lock_timeout = '8s';
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS tool_result jsonb;
CREATE INDEX IF NOT EXISTS audit_turn ON public.audit_logs
 (user_email,(tool_args#>>'{_trace,conversation}'),(tool_args#>>'{_trace,message}'),id)
 WHERE tool_args ? '_trace';
CREATE OR REPLACE FUNCTION vision.record_export() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    ref text := 'mcp-' || NEW.id;
    snapshot jsonb := NEW.solution_json;
    ok boolean := (NEW.tool_result->>'status') IN ('ok','partial') AND snapshot IS NOT NULL;
BEGIN
    INSERT INTO vision.generation_record
        (generation_id,request_id,revision,actor_ref,input_snapshot,tasks_snapshot,
         bom_snapshot,calculation_snapshot,evidence_snapshot,result_snapshot,
         submitted_at,finished_at,state,error_summary)
    VALUES (ref,ref,1,NEW.user_email,NEW.tool_args,
            snapshot->'requirements',snapshot->'bom',snapshot->'formula_results',
            jsonb_build_object('audit_id',NEW.id,'hardware',snapshot->'selected_hardware',
                               'export',NEW.tool_result),
            snapshot,NEW.created_at,clock_timestamp(),
            CASE WHEN ok THEN 'done' ELSE 'failed' END,
            CASE WHEN NOT ok THEN coalesce(NEW.error_message,NEW.result_summary)
                 ELSE NEW.error_message END);
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER vision_export_snapshot AFTER INSERT ON public.audit_logs
FOR EACH ROW WHEN (NEW.tool_name='render_and_export_solution'
                   AND NEW.user_email<>'' AND NEW.tool_result IS NOT NULL)
EXECUTE FUNCTION vision.record_export();
COMMIT;
