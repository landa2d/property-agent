-- Web layer read path (D21 L5, D26) and the reply event (rule 4, D26).
--
-- The screens and the JSON API read through web_reader: LOGIN, BYPASSRLS (the operator screen
-- spans tenants), SELECT on the tables the screens show and nothing else, no write at all.
-- Its password is set by db/migrate.py from WEB_DATABASE_URL. Writes stay where they were:
-- conversations through agent_app, owner decisions through db.approvals on the admin role.

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'web_reader') THEN
        CREATE ROLE web_reader LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO web_reader', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO web_reader;
GRANT SELECT ON tenants, owners, properties, contracts, contract_tenants, clauses,
    conversations, messages, agent_events, cases, case_transitions, bookings, slots, approvals,
    escalations, notifications
    TO web_reader;
ALTER ROLE web_reader SET default_transaction_read_only = on;

-- The final reply of a turn is a step too: which clauses it cited and whether the turn
-- escalated. The text itself stays in messages.
ALTER TABLE agent_events DROP CONSTRAINT agent_events_kind_check;
ALTER TABLE agent_events ADD CONSTRAINT agent_events_kind_check CHECK (kind IN (
    'model_call', 'tool_call', 'tool_error', 'state_change', 'output_blocked', 'reply'));
