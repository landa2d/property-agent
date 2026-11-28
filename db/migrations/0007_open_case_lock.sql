-- Phase 5 review (D25 L2): two conversations of the same tenant could both count 2 open cases
-- and both insert. Counting now happens under a per-tenant transaction lock.
CREATE OR REPLACE FUNCTION limit_open_cases() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('open_cases:' || NEW.tenant_id));
    IF (SELECT count(*) FROM public.cases k JOIN public.case_states st ON st.state = k.state
        WHERE k.tenant_id = NEW.tenant_id AND NOT st.is_final) >= 3 THEN
        RAISE EXCEPTION 'tenant % already has 3 open repair cases', NEW.tenant_id;
    END IF;
    RETURN NEW;
END $$;
