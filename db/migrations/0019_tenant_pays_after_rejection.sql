-- D41: when the owner rejects the cost of a repair the contract puts on the owner, the case
-- closes and goes to the management team; the tenant may still have it done, paying it. That
-- visit is a new case that points at the rejected one, so where its payer came from is a
-- record, and the DB checks it.
ALTER TABLE cases ADD COLUMN after_rejected_case bigint REFERENCES cases(id);
CREATE UNIQUE INDEX cases_one_retry_per_rejection ON cases (after_rejected_case)
    WHERE after_rejected_case IS NOT NULL;
GRANT INSERT (after_rejected_case) ON cases TO agent_app;

CREATE FUNCTION check_after_rejected_case() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    old_case record;
BEGIN
    IF NEW.after_rejected_case IS NULL THEN
        IF TG_OP = 'UPDATE' AND OLD.after_rejected_case IS NOT NULL THEN
            RAISE EXCEPTION 'the rejected case a case follows cannot be removed';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.after_rejected_case IS DISTINCT FROM OLD.after_rejected_case THEN
        RAISE EXCEPTION 'the rejected case a case follows is fixed';
    END IF;
    SELECT k.state, k.tenant_id, k.contract_id, k.category INTO old_case
    FROM public.cases k WHERE k.id = NEW.after_rejected_case;
    IF old_case.state IS DISTINCT FROM 'closed_rejected' THEN
        RAISE EXCEPTION 'case % was not rejected by the owner', NEW.after_rejected_case;
    END IF;
    IF old_case.tenant_id <> NEW.tenant_id OR old_case.contract_id <> NEW.contract_id
       OR old_case.category <> NEW.category THEN
        RAISE EXCEPTION 'a case after a rejection is the same repair, tenant and contract';
    END IF;
    IF NEW.payer IS DISTINCT FROM 'tenant' AND NEW.payer IS NOT NULL THEN
        RAISE EXCEPTION 'after the owner rejected it, only the tenant can pay this repair';
    END IF;
    RETURN NEW;
END $$;
ALTER FUNCTION check_after_rejected_case() OWNER TO rls_definer;

CREATE TRIGGER cases_after_rejected BEFORE INSERT OR UPDATE ON cases
    FOR EACH ROW EXECUTE FUNCTION check_after_rejected_case();
