-- Follow-up to the re-review of 0004 (D14, findings N1-N4).

-- ---------------------------------------------------------------- N1: no leaks through triggers
-- BEFORE triggers run before RLS WITH CHECK. For the agent, refuse a foreign or unknown case
-- first, with the same error RLS gives, before reading anything about it.
CREATE FUNCTION assert_own_case(case_id bigint, tbl text) RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF session_user = 'agent_app' AND NOT EXISTS (
        SELECT 1 FROM public.cases k
        WHERE k.id = case_id AND k.tenant_id = public.current_tenant_id()
    ) THEN
        RAISE EXCEPTION 'new row violates row-level security policy for table "%"', tbl
            USING ERRCODE = 'insufficient_privilege';
    END IF;
END $$;
ALTER FUNCTION assert_own_case(bigint, text) OWNER TO rls_definer;
REVOKE ALL ON FUNCTION assert_own_case(bigint, text) FROM PUBLIC;

-- Offers: own case first, then a case that can still take offers, then the slot rules.
CREATE OR REPLACE FUNCTION check_slot_offer() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.assert_own_case(NEW.case_id, 'slot_offers');
    IF NOT EXISTS (
        SELECT 1 FROM public.cases k
        WHERE k.id = NEW.case_id AND k.state IN ('payer_decided', 'slots_offered', 'confirmed')
    ) THEN
        RAISE EXCEPTION 'case % cannot receive slot offers in its current state', NEW.case_id;
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM public.slots s
        JOIN public.handymen h ON h.id = s.handyman_id
        JOIN public.cases k ON k.id = NEW.case_id
        JOIN public.repair_catalog r ON r.category = k.category
        JOIN public.contracts c ON c.id = k.contract_id
        JOIN public.properties p ON p.id = c.property_id
        WHERE s.id = NEW.slot_id AND s.status = 'free'
          AND r.required_skill = ANY (h.skills) AND p.zone = ANY (h.zones)
    ) THEN
        RAISE EXCEPTION 'slot % is not a free slot of a handyman with the right skill and zone',
            NEW.slot_id;
    END IF;
    RETURN NEW;
END $$;

-- Bookings: own case first; a new booking is always live and always checked (N3).
CREATE OR REPLACE FUNCTION enforce_booking() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    case_state text;
    slot_handyman text;
    slot_status text;
BEGIN
    PERFORM public.assert_own_case(NEW.case_id, 'bookings');
    IF TG_OP = 'UPDATE' AND NEW.case_id <> OLD.case_id THEN
        RAISE EXCEPTION 'a booking cannot move to another case';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.status = 'cancelled' THEN
        RAISE EXCEPTION 'a booking cannot be created as cancelled';
    END IF;
    IF NEW.status = 'cancelled' THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'INSERT' OR NEW.slot_id <> OLD.slot_id OR OLD.status = 'cancelled' THEN
        SELECT s.handyman_id, s.status INTO slot_handyman, slot_status
        FROM public.slots s WHERE s.id = NEW.slot_id FOR UPDATE;
        IF slot_status IS DISTINCT FROM 'free' THEN
            RAISE EXCEPTION 'slot % is not free', NEW.slot_id;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM public.slot_offers o WHERE o.case_id = NEW.case_id AND o.slot_id = NEW.slot_id
        ) THEN
            RAISE EXCEPTION 'slot % was not offered for case %', NEW.slot_id, NEW.case_id;
        END IF;
        NEW.handyman_id := slot_handyman;
    END IF;
    SELECT k.state INTO case_state FROM public.cases k WHERE k.id = NEW.case_id;
    IF NEW.status = 'held' AND case_state <> 'pending_owner_approval' THEN
        RAISE EXCEPTION 'a held booking needs a case pending owner approval (case is %)', case_state;
    END IF;
    IF NEW.status = 'confirmed' AND case_state <> 'confirmed' THEN
        RAISE EXCEPTION 'a confirmed booking needs a confirmed case (case is %)', case_state;
    END IF;
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- N2: release slots when a case ends
GRANT UPDATE (status) ON bookings TO rls_definer;
GRANT SELECT ON bookings TO rls_definer;

CREATE FUNCTION release_bookings_on_close() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state IN ('cancelled', 'escalated', 'closed_rejected') AND NEW.state <> OLD.state THEN
        -- sync_slot_status frees the slot.
        UPDATE public.bookings SET status = 'cancelled'
        WHERE case_id = NEW.id AND status <> 'cancelled';
    END IF;
    RETURN NULL;
END $$;
ALTER FUNCTION release_bookings_on_close() OWNER TO rls_definer;
CREATE TRIGGER cases_release_bookings AFTER UPDATE OF state ON cases
    FOR EACH ROW EXECUTE FUNCTION release_bookings_on_close();

-- At most 3 open cases per tenant: limits slot squatting by legal steps.
CREATE FUNCTION limit_open_cases() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF (SELECT count(*) FROM public.cases k
        WHERE k.tenant_id = NEW.tenant_id
          AND k.state NOT IN ('cancelled', 'escalated', 'closed_rejected')) >= 3 THEN
        RAISE EXCEPTION 'tenant % already has 3 open repair cases', NEW.tenant_id;
    END IF;
    RETURN NEW;
END $$;
ALTER FUNCTION limit_open_cases() OWNER TO rls_definer;
CREATE TRIGGER cases_limit_open BEFORE INSERT ON cases
    FOR EACH ROW EXECUTE FUNCTION limit_open_cases();

-- ---------------------------------------------------------------- N3: smaller gaps
-- Escalations: only from the tenant's own case.
DROP POLICY tenant_escalations ON escalations;
CREATE POLICY escalations_read ON escalations FOR SELECT TO agent_app
    USING (conversation_id IN (SELECT id FROM conversations));
CREATE POLICY escalations_write ON escalations FOR INSERT TO agent_app
    WITH CHECK (
        conversation_id IN (SELECT id FROM conversations)
        AND (case_id IS NULL OR case_id IN (
            SELECT id FROM cases WHERE tenant_id = current_tenant_id()))
    );

-- The definer role does not need handyman names or phones.
REVOKE SELECT ON handymen FROM rls_definer;
GRANT SELECT (id, skills, zones) ON handymen TO rls_definer;

-- No temp tables through other databases either.
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;

-- ---------------------------------------------------------------- N4: reset means delete, not rewrite
CREATE OR REPLACE FUNCTION reject_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') AND session_user <> 'agent_app'
       AND current_setting('app.reset_logs', true) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
