-- Hardening after the independent security review of Phase 2 (D14).

-- ---------------------------------------------------------------- 1. no temp or large objects
-- A temp table named like a real one shadowed it inside SECURITY DEFINER functions
-- (pg_temp is searched first for relations unless listed explicitly).
DO $$ BEGIN
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END $$;
REVOKE EXECUTE ON FUNCTION lo_create(oid), lo_creat(integer), lo_from_bytea(oid, bytea) FROM PUBLIC;

-- ---------------------------------------------------------------- 2. definer role
-- SECURITY DEFINER functions run as this role, not as the superuser: no login, no superuser,
-- only the privileges they need. BYPASSRLS because they must see the real rows to check them.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_definer') THEN
        CREATE ROLE rls_definer NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO rls_definer;
GRANT SELECT ON contract_tenants, contracts, properties, cases, approvals, slots, slot_offers,
    handymen, repair_catalog, case_state_transitions TO rls_definer;
GRANT INSERT ON case_transitions TO rls_definer;
GRANT UPDATE (status) ON slots TO rls_definer;

-- ---------------------------------------------------------------- 3. identity helpers
CREATE OR REPLACE FUNCTION current_tenant_id() RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT nullif(current_setting('app.tenant_id', true), '')
$$;

CREATE OR REPLACE FUNCTION current_contract_ids() RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ct.contract_id FROM public.contract_tenants ct
    WHERE ct.tenant_id = public.current_tenant_id()
$$;
ALTER FUNCTION current_contract_ids() OWNER TO rls_definer;

-- Non-agent roles must say who they act as; no silent default (fail closed).
CREATE OR REPLACE FUNCTION current_actor() RETURNS text
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    claimed text := nullif(current_setting('app.actor', true), '');
BEGIN
    IF session_user = 'agent_app' THEN
        RETURN 'agent';
    END IF;
    IF claimed IS NULL OR claimed NOT IN ('agent', 'owner', 'operator') THEN
        RAISE EXCEPTION 'app.actor must be agent, owner or operator (got %)', coalesce(claimed, 'nothing');
    END IF;
    RETURN claimed;
END $$;

-- ---------------------------------------------------------------- 4. cases: code decides
-- The estimate always comes from the repair catalogue (rule 2), whatever the caller sends.
CREATE FUNCTION set_case_estimate() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    SELECT r.typical_cost_eur INTO NEW.estimated_cost_eur
    FROM public.repair_catalog r WHERE r.category = NEW.category;
    RETURN NEW;
END $$;
ALTER FUNCTION set_case_estimate() OWNER TO rls_definer;
CREATE TRIGGER cases_estimate BEFORE INSERT ON cases
    FOR EACH ROW EXECUTE FUNCTION set_case_estimate();

-- Identity and estimate never change; payer and cause are fixed once the case leaves 'reported'.
CREATE FUNCTION freeze_case_decisions() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF (NEW.conversation_id, NEW.contract_id, NEW.tenant_id, NEW.category, NEW.estimated_cost_eur)
       IS DISTINCT FROM
       (OLD.conversation_id, OLD.contract_id, OLD.tenant_id, OLD.category, OLD.estimated_cost_eur) THEN
        RAISE EXCEPTION 'a case''s identity, category and estimate cannot change';
    END IF;
    IF (NEW.payer, NEW.cause, NEW.cause_justification)
       IS DISTINCT FROM (OLD.payer, OLD.cause, OLD.cause_justification)
       AND OLD.state <> 'reported' THEN
        RAISE EXCEPTION 'payer and cause are fixed once decided (case is %)', OLD.state;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cases_freeze BEFORE UPDATE ON cases
    FOR EACH ROW EXECUTE FUNCTION freeze_case_decisions();

-- Transition table + business preconditions + log, schema-qualified, run as rls_definer.
CREATE OR REPLACE FUNCTION enforce_case_transition() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor text := public.current_actor();
    threshold integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.state <> 'reported' THEN
            RAISE EXCEPTION 'a case must start in state reported, not %', NEW.state;
        END IF;
        INSERT INTO public.case_transitions (case_id, from_state, to_state, actor)
            VALUES (NEW.id, NULL, NEW.state, actor);
        RETURN NEW;
    END IF;
    IF NEW.state = OLD.state THEN
        RETURN NEW;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.case_state_transitions t
        WHERE t.from_state = OLD.state AND t.to_state = NEW.state AND actor = ANY (t.actors)
    ) THEN
        RAISE EXCEPTION 'transition % -> % not allowed for %', OLD.state, NEW.state, actor;
    END IF;
    IF NEW.state = 'payer_decided' AND (NEW.payer IS NULL OR NEW.cause IS NULL) THEN
        RAISE EXCEPTION 'payer and cause must be set before payer_decided';
    END IF;
    IF NEW.state = 'pending_owner_approval' AND NOT EXISTS (
        SELECT 1 FROM public.approvals a WHERE a.case_id = NEW.id AND a.status = 'pending'
    ) THEN
        RAISE EXCEPTION 'case % has no pending approval request', NEW.id;
    END IF;
    IF NEW.state = 'confirmed' THEN
        SELECT p.approval_threshold_eur INTO threshold
        FROM public.contracts c JOIN public.properties p ON p.id = c.property_id
        WHERE c.id = NEW.contract_id;
        IF NEW.payer = 'owner' AND NEW.estimated_cost_eur > threshold AND NOT EXISTS (
            SELECT 1 FROM public.approvals a
            WHERE a.case_id = NEW.id AND a.status = 'approved'
              AND a.amount_eur >= NEW.estimated_cost_eur
        ) THEN
            RAISE EXCEPTION 'owner approval required: cost % exceeds threshold %',
                NEW.estimated_cost_eur, threshold;
        END IF;
    END IF;
    INSERT INTO public.case_transitions (case_id, from_state, to_state, actor)
        VALUES (NEW.id, OLD.state, NEW.state, actor);
    RETURN NEW;
END $$;
ALTER FUNCTION enforce_case_transition() OWNER TO rls_definer;

REVOKE INSERT, UPDATE ON cases FROM agent_app;
GRANT INSERT (conversation_id, contract_id, tenant_id, category, description) ON cases TO agent_app;
GRANT UPDATE (cause, cause_justification, payer, state) ON cases TO agent_app;

-- ---------------------------------------------------------------- 5. offers, bookings, slots
-- An offer must be a free slot of a handyman with the right skill and zone.
CREATE FUNCTION check_slot_offer() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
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
ALTER FUNCTION check_slot_offer() OWNER TO rls_definer;
CREATE TRIGGER slot_offers_check BEFORE INSERT ON slot_offers
    FOR EACH ROW EXECUTE FUNCTION check_slot_offer();

-- A live booking takes a free slot that was offered to its case; its status follows the case.
CREATE FUNCTION enforce_booking() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    case_state text;
    slot_handyman text;
    slot_status text;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.case_id <> OLD.case_id THEN
        RAISE EXCEPTION 'a booking cannot move to another case';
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
        NEW.handyman_id := slot_handyman;  -- derived, never trusted from the caller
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
ALTER FUNCTION enforce_booking() OWNER TO rls_definer;
CREATE TRIGGER bookings_enforce BEFORE INSERT OR UPDATE ON bookings
    FOR EACH ROW EXECUTE FUNCTION enforce_booking();

-- Slot status is derived from bookings; nobody else writes it.
CREATE FUNCTION sync_slot_status() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.status <> 'cancelled'
       AND (NEW.status = 'cancelled' OR NEW.slot_id <> OLD.slot_id) THEN
        UPDATE public.slots SET status = 'free' WHERE id = OLD.slot_id;
    END IF;
    IF NEW.status <> 'cancelled' THEN
        UPDATE public.slots
        SET status = CASE NEW.status WHEN 'held' THEN 'held' ELSE 'booked' END
        WHERE id = NEW.slot_id;
    END IF;
    RETURN NULL;
END $$;
ALTER FUNCTION sync_slot_status() OWNER TO rls_definer;
CREATE TRIGGER bookings_sync_slot AFTER INSERT OR UPDATE ON bookings
    FOR EACH ROW EXECUTE FUNCTION sync_slot_status();

REVOKE UPDATE ON slots FROM agent_app;

-- ---------------------------------------------------------------- 6. own-case writes
-- Reads stay contract-scoped (co-tenants see the flat's repairs); writes only on own cases.
DROP POLICY tenant_slot_offers ON slot_offers;
CREATE POLICY slot_offers_read ON slot_offers FOR SELECT TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY slot_offers_write ON slot_offers FOR INSERT TO agent_app
    WITH CHECK (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()));

DROP POLICY tenant_bookings ON bookings;
CREATE POLICY bookings_read ON bookings FOR SELECT TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY bookings_insert ON bookings FOR INSERT TO agent_app
    WITH CHECK (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()));
CREATE POLICY bookings_update ON bookings FOR UPDATE TO agent_app
    USING (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()))
    WITH CHECK (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()));

-- An approval request: pending, for the owner of the case's own contract, for the case's estimate.
DROP POLICY tenant_approvals ON approvals;
CREATE POLICY approvals_read ON approvals FOR SELECT TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY approvals_request ON approvals FOR INSERT TO agent_app
    WITH CHECK (
        status = 'pending'
        AND EXISTS (
            SELECT 1 FROM cases k JOIN contracts c ON c.id = k.contract_id
            WHERE k.id = approvals.case_id
              AND k.tenant_id = current_tenant_id()
              AND c.owner_id = approvals.owner_id
              AND k.estimated_cost_eur = approvals.amount_eur
        )
    );

-- Notifications go only to people involved in the tenant's own case.
DROP POLICY tenant_notifications ON notifications;
CREATE POLICY notifications_write ON notifications FOR INSERT TO agent_app
    WITH CHECK (
        case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id())
        AND CASE recipient_type
            WHEN 'tenant' THEN recipient_id IN (
                SELECT ct.tenant_id FROM contract_tenants ct JOIN cases k
                    ON k.contract_id = ct.contract_id WHERE k.id = notifications.case_id)
            WHEN 'owner' THEN recipient_id IN (
                SELECT c.owner_id FROM contracts c JOIN cases k
                    ON k.contract_id = c.id WHERE k.id = notifications.case_id)
            WHEN 'handyman' THEN recipient_id IN (
                SELECT s.handyman_id FROM slot_offers o JOIN slots s ON s.id = o.slot_id
                WHERE o.case_id = notifications.case_id)
            ELSE false
        END
    );

-- ---------------------------------------------------------------- 7. logs: no TRUNCATE either
-- Admin can reset only by saying so explicitly in the transaction (dev reseed); the agent never.
CREATE OR REPLACE FUNCTION reject_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF session_user <> 'agent_app' AND current_setting('app.reset_logs', true) = 'on' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;

CREATE TRIGGER agent_events_no_truncate BEFORE TRUNCATE ON agent_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER case_transitions_no_truncate BEFORE TRUNCATE ON case_transitions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();

-- Pin search_path on the remaining functions too.
ALTER FUNCTION check_quote_verbatim() SET search_path = public, pg_catalog, pg_temp;
