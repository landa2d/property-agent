-- Operational tables, case state machine and the business rules the DB enforces for every role
-- (SPEC §4.3, §5; D13, D14). Agent access (role, grants, RLS) is in 0003.
--
-- Rule functions that must read rows the caller cannot see are SECURITY DEFINER, owned by
-- rls_definer (no login, not superuser, BYPASSRLS, only the grants below), with a pinned
-- search_path and schema-qualified tables so temp objects can never shadow them.

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_definer') THEN
        CREATE ROLE rls_definer NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END $$;

-- ================================================================ tables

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

-- Case states and allowed transitions. Must equal domain.cases (tested): every rule below reads
-- these tables instead of repeating state lists.
CREATE TABLE case_states (
    state     text PRIMARY KEY,
    is_final  boolean NOT NULL
);

INSERT INTO case_states (state, is_final) VALUES
    ('reported', false), ('payer_decided', false), ('slots_offered', false),
    ('pending_owner_approval', false), ('confirmed', false),
    ('escalated', true), ('cancelled', true), ('closed_rejected', true);

CREATE TABLE case_state_transitions (
    from_state  text NOT NULL REFERENCES case_states(state),
    to_state    text NOT NULL REFERENCES case_states(state),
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
    estimated_cost_eur   integer CHECK (estimated_cost_eur >= 0),  -- set from repair_catalog
    state                text NOT NULL DEFAULT 'reported' REFERENCES case_states(state),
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
    handyman_id  text NOT NULL REFERENCES handymen(id),  -- derived from the slot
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

GRANT USAGE ON SCHEMA public TO rls_definer;
GRANT SELECT ON contract_tenants, contracts, properties, cases, approvals, slots, slot_offers,
    bookings, repair_catalog, case_states, case_state_transitions TO rls_definer;
GRANT SELECT (id, skills, zones) ON handymen TO rls_definer;
GRANT INSERT ON case_transitions TO rls_definer;
GRANT UPDATE (status) ON slots, bookings TO rls_definer;

-- ================================================================ append-only logs (rule 4)
-- No UPDATE, DELETE or TRUNCATE. An admin may wipe (never rewrite) them only by setting
-- app.reset_logs in the transaction: the seed loader does so on a database with no
-- conversations. The agent never can.

CREATE FUNCTION reject_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') AND session_user <> 'agent_app'
       AND current_setting('app.reset_logs', true) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;

CREATE TRIGGER agent_events_append_only BEFORE UPDATE OR DELETE ON agent_events
    FOR EACH ROW EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER agent_events_no_truncate BEFORE TRUNCATE ON agent_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER case_transitions_append_only BEFORE UPDATE OR DELETE ON case_transitions
    FOR EACH ROW EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER case_transitions_no_truncate BEFORE TRUNCATE ON case_transitions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();

-- ================================================================ cases

-- Who is acting: agent_app is always 'agent'; other roles must say so in app.actor (fail closed).
CREATE FUNCTION current_actor() RETURNS text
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

-- The estimate always comes from the repair catalogue (rule 2), whatever the caller sends.
CREATE FUNCTION set_case_estimate() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    SELECT r.typical_cost_eur INTO NEW.estimated_cost_eur
    FROM public.repair_catalog r WHERE r.category = NEW.category;
    RETURN NEW;
END $$;

-- At most 3 open cases per tenant: limits slot squatting through legal steps.
CREATE FUNCTION limit_open_cases() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF (SELECT count(*) FROM public.cases k JOIN public.case_states st ON st.state = k.state
        WHERE k.tenant_id = NEW.tenant_id AND NOT st.is_final) >= 3 THEN
        RAISE EXCEPTION 'tenant % already has 3 open repair cases', NEW.tenant_id;
    END IF;
    RETURN NEW;
END $$;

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

-- Transition table, business preconditions and the transition log.
CREATE FUNCTION enforce_case_transition() RETURNS trigger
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

-- A case that ends releases its booking (sync_slot_status then frees the slot).
CREATE FUNCTION release_bookings_on_close() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state <> OLD.state
       AND (SELECT st.is_final FROM public.case_states st WHERE st.state = NEW.state) THEN
        UPDATE public.bookings SET status = 'cancelled'
        WHERE case_id = NEW.id AND status <> 'cancelled';
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER cases_estimate BEFORE INSERT ON cases
    FOR EACH ROW EXECUTE FUNCTION set_case_estimate();
CREATE TRIGGER cases_limit_open BEFORE INSERT ON cases
    FOR EACH ROW EXECUTE FUNCTION limit_open_cases();
CREATE TRIGGER cases_transition_insert AFTER INSERT ON cases
    FOR EACH ROW EXECUTE FUNCTION enforce_case_transition();
CREATE TRIGGER cases_freeze BEFORE UPDATE ON cases
    FOR EACH ROW EXECUTE FUNCTION freeze_case_decisions();
CREATE TRIGGER cases_transition_update BEFORE UPDATE OF state ON cases
    FOR EACH ROW EXECUTE FUNCTION enforce_case_transition();
CREATE TRIGGER cases_release_bookings AFTER UPDATE OF state ON cases
    FOR EACH ROW EXECUTE FUNCTION release_bookings_on_close();

-- ================================================================ offers, bookings, slots
-- assert_own_case() is defined in 0003: for the agent, a foreign case is refused first, with
-- the same error RLS gives, so these triggers never reveal anything about it (D14 N1).

-- An offer: a case that may move to slots_offered, a free slot, a handyman with the right skill
-- and zone.
CREATE FUNCTION check_slot_offer() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.assert_own_case(NEW.case_id, 'slot_offers');
    IF NOT EXISTS (
        SELECT 1 FROM public.cases k JOIN public.case_state_transitions t
            ON t.from_state = k.state AND t.to_state = 'slots_offered'
        WHERE k.id = NEW.case_id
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

-- A live booking takes a free slot offered to its case; its handyman comes from the slot;
-- 'held' needs a case pending approval, 'confirmed' a confirmed case.
CREATE FUNCTION enforce_booking() RETURNS trigger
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
        NEW.handyman_id := slot_handyman;  -- never trusted from the caller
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

CREATE TRIGGER slot_offers_check BEFORE INSERT ON slot_offers
    FOR EACH ROW EXECUTE FUNCTION check_slot_offer();
CREATE TRIGGER bookings_enforce BEFORE INSERT OR UPDATE ON bookings
    FOR EACH ROW EXECUTE FUNCTION enforce_booking();
CREATE TRIGGER bookings_sync_slot AFTER INSERT OR UPDATE ON bookings
    FOR EACH ROW EXECUTE FUNCTION sync_slot_status();

-- ================================================================ ownership

ALTER FUNCTION set_case_estimate() OWNER TO rls_definer;
ALTER FUNCTION limit_open_cases() OWNER TO rls_definer;
ALTER FUNCTION enforce_case_transition() OWNER TO rls_definer;
ALTER FUNCTION release_bookings_on_close() OWNER TO rls_definer;
ALTER FUNCTION check_slot_offer() OWNER TO rls_definer;
ALTER FUNCTION enforce_booking() OWNER TO rls_definer;
ALTER FUNCTION sync_slot_status() OWNER TO rls_definer;
