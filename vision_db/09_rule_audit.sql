-- 兼容规则可由受控 SQL 维护。完整变更只存入受限层，后台日志仅展示标识、版本和审核状态。
BEGIN;
SET LOCAL lock_timeout='8s';
CREATE OR REPLACE FUNCTION vision.record_rule_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    previous jsonb;
    changed jsonb;
    target_id text;
    operation text := 'rule_' || lower(TG_OP);
BEGIN
    IF TG_OP <> 'INSERT' THEN previous := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN changed := to_jsonb(NEW); END IF;
    IF previous IS NOT DISTINCT FROM changed THEN RETURN NULL; END IF;
    target_id := coalesce(changed, previous)->>'rule_id';
    INSERT INTO vision.audit_log(actor_ref,object_type,object_key,action,before_data,after_data)
    VALUES (current_user,'compatibility_rule',target_id,operation,previous,changed);
    INSERT INTO public.admin_operation_logs(operator_email,action,target,detail)
    VALUES ('db/' || current_user,operation,target_id,jsonb_build_object(
      'previous_id',previous->>'rule_id','previous_version',previous->>'version',
      'version',changed->>'version','previous_status',previous->>'status','status',changed->>'status'));
    RETURN NULL;
END;
$$;
CREATE OR REPLACE TRIGGER vision_rule_changes
AFTER INSERT OR UPDATE OR DELETE ON vision.compatibility_rule
FOR EACH ROW EXECUTE FUNCTION vision.record_rule_change();
COMMIT;
