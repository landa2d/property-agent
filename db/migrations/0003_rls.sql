-- Agent access: role, least-privilege grants and Row Level Security (SPEC §4.4; D6, D13, D14).
--
-- The agent connects as agent_app (LOGIN, no BYPASSRLS; password set by db/migrate.py from
-- AGENT_DATABASE_URL). Each tool call runs in a transaction that sets app.tenant_id and
-- app.contract_id from the server-side session (D16). Rows are visible only for that contract,
-- and only if the tenant is on it. Without the settings every policy returns no rows: fail closed.

-- ================================================================ database-level hardening
-- No temp objects (they could shadow tables), no large objects, no other databases.
DO $$ BEGIN
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END $$;
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION lo_create(oid), lo_creat(integer), lo_from_bytea(oid, bytea) FROM PUBLIC;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_app') THEN
        CREATE ROLE agent_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO agent_app', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO agent_app;

-- ================================================================ identity helpers

CREATE FUNCTION current_tenant_id() RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT nullif(current_setting('app.tenant_id', true), '')
$$;

-- The session's contract, if the current tenant is on it (zero or one row). A tenant with
-- several contracts sees only the one of this session. SECURITY DEFINER reads contract_tenants
-- without RLS, which avoids recursive policies; it only answers for the session's settings.
CREATE FUNCTION current_contract_ids() RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ct.contract_id FROM public.contract_tenants ct
    WHERE ct.tenant_id = public.current_tenant_id()
      AND ct.contract_id = nullif(current_setting('app.contract_id', true), '')
$$;

-- Used by the 0002 triggers: for the agent, a case that is not its own is refused with the
-- same error RLS gives, before anything about it is read.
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

ALTER FUNCTION current_contract_ids() OWNER TO rls_definer;
ALTER FUNCTION assert_own_case(bigint, text) OWNER TO rls_definer;
REVOKE ALL ON FUNCTION current_contract_ids() FROM PUBLIC;
REVOKE ALL ON FUNCTION assert_own_case(bigint, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION current_contract_ids() TO agent_app;

-- ================================================================ grants (least privilege)

-- Contract data and parties: read only.
GRANT SELECT ON contracts, contract_tenants, clauses, contract_terms, owners, tenants, properties
    TO agent_app;
-- Shared catalogue data: read only; handymen without their phone number. Slot status is
-- written only by the booking triggers.
GRANT SELECT ON repair_catalog, slots, case_states, case_state_transitions TO agent_app;
GRANT SELECT (id, name, skills, zones) ON handymen TO agent_app;

-- Conversations and cases. No column for the estimate: it comes from the catalogue.
GRANT SELECT, INSERT ON conversations, messages, slot_offers, escalations TO agent_app;
GRANT SELECT ON cases TO agent_app;
GRANT INSERT (conversation_id, contract_id, tenant_id, category, description) ON cases TO agent_app;
GRANT UPDATE (cause, cause_justification, payer, state) ON cases TO agent_app;
GRANT SELECT, INSERT ON bookings TO agent_app;
GRANT UPDATE (status, slot_id) ON bookings TO agent_app;
-- Approvals: the agent can request one and read it, never decide it.
GRANT SELECT, INSERT ON approvals TO agent_app;
-- case_transitions is written only by the trigger; the agent can read it.
GRANT SELECT ON case_transitions TO agent_app;
-- Logs and outbox: write only.
GRANT INSERT ON agent_events, notifications TO agent_app;

-- ================================================================ policies

ALTER TABLE contracts        ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract_tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE clauses          ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract_terms   ENABLE ROW LEVEL SECURITY;
ALTER TABLE owners           ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants          ENABLE ROW LEVEL SECURITY;
ALTER TABLE properties       ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations    ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages         ENABLE ROW LEVEL SECURITY;
ALTER TABLE cases            ENABLE ROW LEVEL SECURITY;
ALTER TABLE case_transitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE slot_offers      ENABLE ROW LEVEL SECURITY;
ALTER TABLE bookings         ENABLE ROW LEVEL SECURITY;
ALTER TABLE approvals        ENABLE ROW LEVEL SECURITY;
ALTER TABLE escalations      ENABLE ROW LEVEL SECURITY;
ALTER TABLE notifications    ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_events     ENABLE ROW LEVEL SECURITY;

-- Contract-scoped reads: every tenant on the contract (co-tenants share the flat).
CREATE POLICY tenant_contracts ON contracts TO agent_app
    USING (id IN (SELECT current_contract_ids()));
CREATE POLICY tenant_contract_tenants ON contract_tenants TO agent_app
    USING (contract_id IN (SELECT current_contract_ids()));
CREATE POLICY tenant_clauses ON clauses TO agent_app
    USING (contract_id IN (SELECT current_contract_ids()));
CREATE POLICY tenant_contract_terms ON contract_terms TO agent_app
    USING (contract_id IN (SELECT current_contract_ids()));
CREATE POLICY tenant_owners ON owners TO agent_app
    USING (id IN (SELECT owner_id FROM contracts));
CREATE POLICY tenant_tenants ON tenants TO agent_app
    USING (id IN (SELECT tenant_id FROM contract_tenants));
CREATE POLICY tenant_properties ON properties TO agent_app
    USING (id IN (SELECT property_id FROM contracts));

-- Person-scoped: a tenant's own conversations only, not a co-tenant's (D13).
CREATE POLICY tenant_conversations ON conversations TO agent_app
    USING (tenant_id = current_tenant_id() AND contract_id IN (SELECT current_contract_ids()))
    WITH CHECK (
        tenant_id = current_tenant_id() AND contract_id IN (SELECT current_contract_ids())
    );
CREATE POLICY tenant_messages ON messages TO agent_app
    USING (conversation_id IN (SELECT id FROM conversations));
CREATE POLICY tenant_agent_events ON agent_events FOR INSERT TO agent_app
    WITH CHECK (conversation_id IN (SELECT id FROM conversations));

-- Cases and what hangs off them: contract-scoped reads, writes only on the tenant's own cases.
CREATE POLICY tenant_cases ON cases TO agent_app
    USING (contract_id IN (SELECT current_contract_ids()))
    WITH CHECK (
        contract_id IN (SELECT current_contract_ids())
        AND tenant_id = current_tenant_id()
        AND conversation_id IN (SELECT id FROM conversations)
    );
CREATE POLICY tenant_case_transitions ON case_transitions FOR SELECT TO agent_app
    USING (case_id IN (SELECT id FROM cases));

CREATE POLICY slot_offers_read ON slot_offers FOR SELECT TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY slot_offers_write ON slot_offers FOR INSERT TO agent_app
    WITH CHECK (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()));

CREATE POLICY bookings_read ON bookings FOR SELECT TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY bookings_insert ON bookings FOR INSERT TO agent_app
    WITH CHECK (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()));
CREATE POLICY bookings_update ON bookings FOR UPDATE TO agent_app
    USING (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()))
    WITH CHECK (case_id IN (SELECT id FROM cases WHERE tenant_id = current_tenant_id()));

-- An approval request: pending, for the owner of the case's own contract, for the case's estimate.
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

CREATE POLICY escalations_read ON escalations FOR SELECT TO agent_app
    USING (conversation_id IN (SELECT id FROM conversations));
CREATE POLICY escalations_write ON escalations FOR INSERT TO agent_app
    WITH CHECK (
        conversation_id IN (SELECT id FROM conversations)
        AND (case_id IS NULL OR case_id IN (
            SELECT id FROM cases WHERE tenant_id = current_tenant_id()))
    );

-- Notifications go only to people involved in the tenant's own case.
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
