-- D41 review: the refusal for a case after a rejection no longer differs by the other case's
-- state or owner, so raw SQL as agent_app learns nothing about another tenant's cases.
CREATE OR REPLACE FUNCTION check_after_rejected_case() RETURNS trigger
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
    -- One message for every reason, so it tells nothing about another tenant's cases.
    IF old_case.state IS DISTINCT FROM 'closed_rejected' OR old_case.tenant_id <> NEW.tenant_id
       OR old_case.contract_id <> NEW.contract_id OR old_case.category <> NEW.category THEN
        RAISE EXCEPTION 'a case can only follow this tenant''s own case for the same repair, '
            'rejected by the owner';
    END IF;
    IF NEW.payer IS DISTINCT FROM 'tenant' AND NEW.payer IS NOT NULL THEN
        RAISE EXCEPTION 'after the owner rejected it, only the tenant can pay this repair';
    END IF;
    RETURN NEW;
END $$;
