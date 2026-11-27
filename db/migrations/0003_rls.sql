-- Row Level Security and the agent role (SPEC §4.4, D6, D10a, D13).
--
-- The agent connects as agent_app (LOGIN, no BYPASSRLS; password set by db/migrate.py from
-- AGENT_DATABASE_URL). Each request runs in a transaction that calls
-- set_config('app.tenant_id', <session tenant>, true). Without that setting every policy
-- sees NULL and returns no rows: fail closed.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_app') THEN
        CREATE ROLE agent_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END $$;

DO $$ BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO agent_app', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO agent_app;

-- ---------------------------------------------------------------- identity helpers

CREATE FUNCTION current_tenant_id() RETURNS text LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.tenant_id', true), '')
$$;

-- Contracts of the current tenant. SECURITY DEFINER reads contract_tenants without RLS,
-- which avoids recursive policies; it only ever answers for current_tenant_id().
CREATE FUNCTION current_contract_ids() RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT contract_id FROM contract_tenants WHERE tenant_id = current_tenant_id()
$$;
REVOKE ALL ON FUNCTION current_contract_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION current_contract_ids() TO agent_app;

-- ---------------------------------------------------------------- grants (least privilege)

-- Contract data and parties: read only.
GRANT SELECT ON contracts, contract_tenants, clauses, contract_terms, owners, tenants, properties
    TO agent_app;
-- Shared catalogue data: read only; handymen without their phone number.
GRANT SELECT ON repair_catalog, slots, case_state_transitions TO agent_app;
GRANT SELECT (id, name, skills, zones) ON handymen TO agent_app;
GRANT UPDATE (status) ON slots TO agent_app;

-- Conversation and case data.
GRANT SELECT, INSERT ON conversations, messages, slot_offers, escalations TO agent_app;
GRANT SELECT, INSERT ON cases TO agent_app;
GRANT UPDATE (cause, cause_justification, payer, estimated_cost_eur, state) ON cases TO agent_app;
GRANT SELECT, INSERT ON bookings TO agent_app;
GRANT UPDATE (status, slot_id) ON bookings TO agent_app;
-- Approvals: the agent can request one and read it, never decide it.
GRANT SELECT, INSERT ON approvals TO agent_app;
-- case_transitions is written only by the trigger; the agent can read it.
GRANT SELECT ON case_transitions TO agent_app;
-- Logs and outbox: write only.
GRANT INSERT ON agent_events, notifications TO agent_app;

-- ---------------------------------------------------------------- policies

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

-- Contract-scoped: visible to every tenant on the contract (co-tenants share the flat).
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

CREATE POLICY tenant_cases ON cases TO agent_app
    USING (contract_id IN (SELECT current_contract_ids()))
    WITH CHECK (
        contract_id IN (SELECT current_contract_ids())
        AND tenant_id = current_tenant_id()
        AND conversation_id IN (SELECT id FROM conversations)
    );
CREATE POLICY tenant_case_transitions ON case_transitions TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY tenant_slot_offers ON slot_offers TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY tenant_bookings ON bookings TO agent_app
    USING (case_id IN (SELECT id FROM cases));
CREATE POLICY tenant_approvals ON approvals TO agent_app
    USING (case_id IN (SELECT id FROM cases))
    WITH CHECK (
        case_id IN (SELECT id FROM cases)
        AND status = 'pending'
        AND owner_id IN (SELECT owner_id FROM contracts)
    );
CREATE POLICY tenant_notifications ON notifications FOR INSERT TO agent_app
    WITH CHECK (case_id IN (SELECT id FROM cases));

-- Person-scoped: a tenant's own conversations only, not a co-tenant's (D13).
CREATE POLICY tenant_conversations ON conversations TO agent_app
    USING (tenant_id = current_tenant_id())
    WITH CHECK (
        tenant_id = current_tenant_id() AND contract_id IN (SELECT current_contract_ids())
    );
CREATE POLICY tenant_messages ON messages TO agent_app
    USING (conversation_id IN (SELECT id FROM conversations));
CREATE POLICY tenant_escalations ON escalations TO agent_app
    USING (conversation_id IN (SELECT id FROM conversations))
    WITH CHECK (
        conversation_id IN (SELECT id FROM conversations)
        AND (case_id IS NULL OR case_id IN (SELECT id FROM cases))
    );
CREATE POLICY tenant_agent_events ON agent_events FOR INSERT TO agent_app
    WITH CHECK (conversation_id IN (SELECT id FROM conversations));
