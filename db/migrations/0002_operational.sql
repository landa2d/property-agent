-- Operational tables (SPEC §4.3) and the case state machine (SPEC §5, D13).

CREATE TABLE conversations (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id    text NOT NULL REFERENCES tenants(id),
    contract_id  text NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE messages (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id  bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             text NOT NULL CHECK (role IN ('user', 'assistant')),
    content          text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

-- Allowed case transitions. Must equal domain.cases.TRANSITIONS (tested).
CREATE TABLE case_state_transitions (
    from_state  text NOT NULL,
    to_state    text NOT NULL,
    actors      text[] NOT NULL,
    PRIMARY KEY (from_state, to_state)
);

INSERT INTO case_state_transitions (from_state, to_state, actors) VALUES
    ('reported',               'payer_decided',          '{agent}'),
    ('reported',               'escalated',              '{agent,operator}'),
    ('reported',               'cancelled',              '{agent,operator}'),
    ('payer_decided',          'slots_offered',          '{agent}'),
    ('payer_decided',          'escalated',              '{agent,operator}'),
    ('payer_decided',          'cancelled',              '{agent,operator}'),
    ('slots_offered',          'slots_offered',          '{agent}'),
    ('slots_offered',          'pending_owner_approval', '{agent}'),
    ('slots_offered',          'confirmed',              '{agent}'),
    ('slots_offered',          'escalated',              '{agent,operator}'),
    ('slots_offered',          'cancelled',              '{agent,operator}'),
    ('pending_owner_approval', 'confirmed',              '{owner,operator}'),
    ('pending_owner_approval', 'closed_rejected',        '{owner,operator}'),
    ('pending_owner_approval', 'escalated',              '{agent,operator}'),
    ('pending_owner_approval', 'cancelled',              '{agent,operator}'),
    ('confirmed',              'slots_offered',          '{agent}'),
    ('confirmed',              'escalated',              '{agent,operator}'),
    ('confirmed',              'cancelled',              '{agent,operator}');

CREATE TABLE cases (
    id                   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id      bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    contract_id          text NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    tenant_id            text NOT NULL REFERENCES tenants(id),
    category             text NOT NULL REFERENCES repair_catalog(category),
    description          text NOT NULL,
    cause                text CHECK (cause IN ('daily_wear', 'age', 'misuse', 'common_element', 'unclear')),
    cause_justification  text,
    payer                text CHECK (payer IN ('owner', 'tenant')),
    estimated_cost_eur   integer CHECK (estimated_cost_eur >= 0),
    state                text NOT NULL DEFAULT 'reported' CHECK (state IN (
        'reported', 'payer_decided', 'slots_offered', 'pending_owner_approval',
        'confirmed', 'escalated', 'cancelled', 'closed_rejected')),
    created_at           timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE case_transitions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id     bigint NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    from_state  text,  -- NULL when the case is created
    to_state    text NOT NULL,
    actor       text NOT NULL CHECK (actor IN ('agent', 'owner', 'operator')),
    at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE slot_offers (
    case_id     bigint NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    slot_id     bigint NOT NULL REFERENCES slots(id) ON DELETE CASCADE,
    offered_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, slot_id)
);

CREATE TABLE bookings (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id      bigint NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    slot_id      bigint NOT NULL REFERENCES slots(id) ON DELETE CASCADE,
    handyman_id  text NOT NULL REFERENCES handymen(id),
    status       text NOT NULL CHECK (status IN ('held', 'confirmed', 'cancelled')),
    created_at   timestamptz NOT NULL DEFAULT now()
);
-- No double booking: a slot has at most one live booking, a case at most one.
CREATE UNIQUE INDEX bookings_one_live_per_slot ON bookings (slot_id) WHERE status <> 'cancelled';
CREATE UNIQUE INDEX bookings_one_live_per_case ON bookings (case_id) WHERE status <> 'cancelled';

CREATE TABLE approvals (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id     bigint NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    owner_id    text NOT NULL REFERENCES owners(id),
    amount_eur  integer NOT NULL CHECK (amount_eur >= 0),
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    decided_at  timestamptz,
    CHECK ((status = 'pending') = (decided_at IS NULL))
);
CREATE UNIQUE INDEX approvals_one_pending_per_case ON approvals (case_id) WHERE status = 'pending';

CREATE TABLE escalations (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id  bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    case_id          bigint REFERENCES cases(id) ON DELETE CASCADE,
    reason           text NOT NULL,
    status           text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at       timestamptz NOT NULL DEFAULT now()
);

-- Outbox: records only; a worker would deliver them at scale.
CREATE TABLE notifications (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id         bigint NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    recipient_type  text NOT NULL CHECK (recipient_type IN ('tenant', 'owner', 'handyman')),
    recipient_id    text NOT NULL,
    kind            text NOT NULL,
    payload         jsonb NOT NULL DEFAULT '{}',
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE agent_events (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id    bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    turn               integer NOT NULL,
    seq                integer NOT NULL,
    kind               text NOT NULL CHECK (kind IN (
        'model_call', 'tool_call', 'tool_error', 'state_change', 'output_blocked')),
    payload            jsonb NOT NULL DEFAULT '{}',
    input_tokens       integer,
    output_tokens      integer,
    cache_read_tokens  integer,
    cost_usd           numeric(10, 6),
    latency_ms         integer,
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, turn, seq)
);

-- Append-only logs (rule 4): no UPDATE or DELETE, for any role.
CREATE FUNCTION reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;

CREATE TRIGGER agent_events_append_only BEFORE UPDATE OR DELETE ON agent_events
    FOR EACH ROW EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER case_transitions_append_only BEFORE UPDATE OR DELETE ON case_transitions
    FOR EACH ROW EXECUTE FUNCTION reject_mutation();

-- Who is acting: the agent role is always 'agent'; other roles say so in app.actor.
CREATE FUNCTION current_actor() RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN session_user = 'agent_app' THEN 'agent'
                ELSE coalesce(nullif(current_setting('app.actor', true), ''), 'operator') END
$$;

-- Enforce the transition table and log every state change. SECURITY DEFINER so the
-- agent role can trigger the log insert without being able to write the log itself.
CREATE FUNCTION enforce_case_transition() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    actor text := current_actor();
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.state <> 'reported' THEN
            RAISE EXCEPTION 'a case must start in state reported, not %', NEW.state;
        END IF;
        INSERT INTO case_transitions (case_id, from_state, to_state, actor)
            VALUES (NEW.id, NULL, NEW.state, actor);
        RETURN NEW;
    END IF;
    IF NEW.state = OLD.state THEN
        RETURN NEW;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM case_state_transitions
        WHERE from_state = OLD.state AND to_state = NEW.state AND actor = ANY (actors)
    ) THEN
        RAISE EXCEPTION 'transition % -> % not allowed for %', OLD.state, NEW.state, actor;
    END IF;
    INSERT INTO case_transitions (case_id, from_state, to_state, actor)
        VALUES (NEW.id, OLD.state, NEW.state, actor);
    RETURN NEW;
END $$;

CREATE TRIGGER cases_transition_insert AFTER INSERT ON cases
    FOR EACH ROW EXECUTE FUNCTION enforce_case_transition();
CREATE TRIGGER cases_transition_update BEFORE UPDATE OF state ON cases
    FOR EACH ROW EXECUTE FUNCTION enforce_case_transition();
