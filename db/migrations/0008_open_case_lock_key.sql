-- Phase 5 review verification (D25 I1): the open-cases lock used the one-bigint key space the
-- turn lock also uses (conversation ids); the two-int form has its own.
CREATE OR REPLACE FUNCTION limit_open_cases() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(1, hashtext(NEW.tenant_id));  -- own key space (two-int form)
    IF (SELECT count(*) FROM public.cases k JOIN public.case_states st ON st.state = k.state
        WHERE k.tenant_id = NEW.tenant_id AND NOT st.is_final) >= 3 THEN
        RAISE EXCEPTION 'tenant % already has 3 open repair cases', NEW.tenant_id;
    END IF;
    RETURN NEW;
END $$;
