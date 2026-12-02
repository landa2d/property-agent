-- D42: a tenant asks for something only the owner can allow (a pet, subletting, works) and the
-- lease leaves it to the owner or does not settle it. The agent sends the owner a request,
-- tracked like a repair approval: the owner approves or rejects it, the tenant is told. Each
-- request is also a hand-off to a person (an escalation), so the team sees it too.
CREATE TABLE owner_requests (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    escalation_id  bigint NOT NULL UNIQUE REFERENCES escalations(id) ON DELETE CASCADE,
    conversation_id bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    contract_id    text NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    tenant_id      text NOT NULL REFERENCES tenants(id),
    owner_id       text NOT NULL REFERENCES owners(id),
    field          text NOT NULL
        CHECK (field IN ('pets', 'subletting_and_occupants', 'works_and_alterations')),
    request        text NOT NULL CHECK (length(request) BETWEEN 15 AND 1000),
    status         text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    decided_at     timestamptz,
    CHECK ((status = 'pending') = (decided_at IS NULL))
);
-- One open question per subject at a time.
CREATE UNIQUE INDEX owner_requests_one_pending ON owner_requests (tenant_id, contract_id, field)
    WHERE status = 'pending';

GRANT SELECT, INSERT (escalation_id, conversation_id, contract_id, tenant_id, owner_id, field,
    request) ON owner_requests TO agent_app;
GRANT SELECT ON owner_requests TO web_reader;
ALTER TABLE owner_requests ENABLE ROW LEVEL SECURITY;

CREATE POLICY owner_requests_read ON owner_requests FOR SELECT TO agent_app
    USING (tenant_id = current_tenant_id() AND contract_id IN (SELECT current_contract_ids()));
-- The agent asks only for the session's tenant, on their contract, to that contract's owner,
-- through an escalation of this very conversation; it can never decide one.
CREATE POLICY owner_requests_ask ON owner_requests FOR INSERT TO agent_app
    WITH CHECK (
        status = 'pending'
        AND tenant_id = current_tenant_id()
        AND contract_id IN (SELECT current_contract_ids())
        AND conversation_id IN (SELECT id FROM conversations)
        AND owner_id = (SELECT c.owner_id FROM contracts c WHERE c.id = owner_requests.contract_id)
        AND escalation_id IN (
            SELECT e.id FROM escalations e
            WHERE e.conversation_id = owner_requests.conversation_id AND e.case_id IS NULL)
    );
