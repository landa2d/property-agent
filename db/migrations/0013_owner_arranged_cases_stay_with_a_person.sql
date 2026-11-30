-- Hardening after the Phase 8 security review (D36).
--
-- A case for an owner-arranged appliance (D34) has no estimate. The confirm check compares
-- `estimated_cost_eur > threshold`, which is NULL, not true, for such a case, so a case moved
-- down the booking path by a tool bug or by SQL as agent_app could be confirmed with no approval.
-- Such a case may only be escalated or cancelled; the domain refuses the same
-- (domain.cases.OWNER_ARRANGED_EXITS).

CREATE FUNCTION owner_arranged_case_exits() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state NOT IN ('escalated', 'cancelled') AND EXISTS (
        SELECT 1 FROM public.repair_catalog r
        WHERE r.category = NEW.category AND r.owner_arranges
    ) THEN
        RAISE EXCEPTION 'case % is arranged by the owner: it can only be escalated or cancelled',
            NEW.id;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER cases_owner_arranged_exits
    BEFORE UPDATE OF state ON cases
    FOR EACH ROW WHEN (OLD.state IS DISTINCT FROM NEW.state)
    EXECUTE FUNCTION owner_arranged_case_exits();
