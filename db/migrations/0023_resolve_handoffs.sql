-- D43: what is handed to a person can be resolved, and the agent hears about it.
--
-- The team approves or rejects a hand-off, or passes it to the owner, who approves or rejects
-- it. For a repair case handed over (an appliance the owner arranges, an unclear cause, a lease
-- that does not say who pays, no technician), approving sets who pays and the estimate, and the
-- case goes back to booking; above the owner's limit only the owner can approve the cost, so
-- the case goes to the owner as a normal cost approval (D39).

-- A hand-off is no longer the end of a case.
UPDATE case_states SET is_final = false WHERE state = 'escalated';
INSERT INTO case_state_transitions (from_state, to_state, actors) VALUES
    ('escalated', 'escalated',              '{agent,operator}'),
    ('escalated', 'cancelled',              '{agent,operator}'),
    ('escalated', 'payer_decided',          '{operator}'),
    ('escalated', 'pending_owner_approval', '{operator}');

ALTER TABLE escalations
    ADD COLUMN decision       text CHECK (decision IN ('approved', 'rejected')),
    ADD COLUMN decided_by     text CHECK (decided_by IN ('team', 'owner')),
    ADD COLUMN decided_at     timestamptz,
    ADD COLUMN owner_asked_at timestamptz,
    ADD COLUMN payer          text CHECK (payer IN ('owner', 'tenant')),
    ADD COLUMN estimate_eur   integer CHECK (estimate_eur >= 0),
    ADD CONSTRAINT escalations_decided CHECK (
        (decision IS NULL) = (decided_at IS NULL) AND (decision IS NULL) = (decided_by IS NULL));

-- The transition check reads the team's recorded decision.
GRANT SELECT ON escalations TO rls_definer;

-- The agent role opens hand-offs; it never resolves one.
CREATE POLICY escalations_open_only ON escalations AS RESTRICTIVE FOR INSERT TO agent_app
    WITH CHECK (status = 'open' AND decision IS NULL AND decided_by IS NULL
                AND decided_at IS NULL AND owner_asked_at IS NULL AND payer IS NULL
                AND estimate_eur IS NULL);

-- An appliance the owner arranges had no estimate, so it could only be handed over (0013).
-- Once the team sets one, it follows the booking path like any repair.
CREATE OR REPLACE FUNCTION owner_arranged_case_exits() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state NOT IN ('escalated', 'cancelled') AND NEW.estimated_cost_eur IS NULL
       AND EXISTS (SELECT 1 FROM public.repair_catalog r
                   WHERE r.category = NEW.category AND r.owner_arranges) THEN
        RAISE EXCEPTION 'case % is arranged by the owner and has no estimate: it can only be'
            ' escalated or cancelled', NEW.id;
    END IF;
    RETURN NEW;
END $$;

-- Payer and estimate stay fixed, except that the team (or the owner) may set the ones a case
-- handed over did not have when it goes on (D43).
CREATE OR REPLACE FUNCTION freeze_case_decisions() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    resumed boolean := OLD.state = 'escalated'
        AND NEW.state IN ('payer_decided', 'pending_owner_approval')
        AND public.current_actor() IN ('owner', 'operator');
BEGIN
    IF (NEW.conversation_id, NEW.contract_id, NEW.tenant_id, NEW.category)
       IS DISTINCT FROM (OLD.conversation_id, OLD.contract_id, OLD.tenant_id, OLD.category) THEN
        RAISE EXCEPTION 'a case''s identity, category and estimate cannot change';
    END IF;
    IF NEW.estimated_cost_eur IS DISTINCT FROM OLD.estimated_cost_eur
       AND NOT (resumed AND OLD.estimated_cost_eur IS NULL) THEN
        RAISE EXCEPTION 'a case''s identity, category and estimate cannot change';
    END IF;
    IF (NEW.cause, NEW.cause_justification) IS DISTINCT FROM (OLD.cause, OLD.cause_justification)
       AND OLD.state <> 'reported' THEN
        RAISE EXCEPTION 'payer and cause are fixed once decided (case is %)', OLD.state;
    END IF;
    IF NEW.payer IS DISTINCT FROM OLD.payer AND OLD.state <> 'reported' AND NOT (
        OLD.state = 'pending_owner_review' AND NEW.state = 'payer_decided'
        AND OLD.payer = 'tenant' AND NEW.payer = 'owner'
        AND public.current_actor() IN ('owner', 'operator')
    ) AND NOT (resumed AND OLD.payer IS NULL) THEN
        RAISE EXCEPTION 'payer and cause are fixed once decided (case is %)', OLD.state;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION enforce_case_transition() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor text := public.current_actor();
    threshold integer;
    service boolean;
    review text;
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
    SELECT r.paid_by_tenant INTO service FROM public.repair_catalog r WHERE r.category = NEW.category;
    IF NEW.state = 'payer_decided' AND OLD.state = 'reported' THEN
        IF NEW.payer IS NULL OR (NEW.cause IS NULL AND NOT service) THEN
            RAISE EXCEPTION 'payer and cause must be set before payer_decided';
        END IF;
        IF service AND NEW.payer <> 'tenant' THEN
            RAISE EXCEPTION 'a paid service (%) is paid by the tenant unless the owner agrees',
                NEW.category;
        END IF;
    END IF;
    IF NEW.state = 'pending_owner_approval' AND NOT EXISTS (
        SELECT 1 FROM public.approvals a
        WHERE a.case_id = NEW.id AND a.status = 'pending' AND a.kind = 'cost'
    ) THEN
        RAISE EXCEPTION 'case % has no pending approval request', NEW.id;
    END IF;
    IF NEW.state = 'pending_owner_review' THEN
        IF NEW.payer IS DISTINCT FROM 'tenant' THEN
            RAISE EXCEPTION 'only a case the tenant pays can go to the owner for review';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM public.approvals a
            WHERE a.case_id = NEW.id AND a.status = 'pending' AND a.kind = 'payer'
        ) THEN
            RAISE EXCEPTION 'case % has no pending review request', NEW.id;
        END IF;
        IF EXISTS (
            SELECT 1 FROM public.bookings b WHERE b.case_id = NEW.id AND b.status <> 'cancelled'
        ) THEN
            RAISE EXCEPTION 'case % has a visit; it cannot go to the owner for review', NEW.id;
        END IF;
    END IF;
    IF OLD.state = 'pending_owner_review' AND NEW.state = 'payer_decided' THEN
        SELECT a.status INTO review FROM public.approvals a
        WHERE a.case_id = NEW.id AND a.kind = 'payer' ORDER BY a.id DESC LIMIT 1;
        IF review IS DISTINCT FROM (CASE WHEN NEW.payer = 'owner' THEN 'approved' ELSE 'rejected' END) THEN
            RAISE EXCEPTION 'the payer after a review must follow the owner''s decision (%)',
                coalesce(review, 'none');
        END IF;
    END IF;
    IF OLD.state = 'pending_owner_approval' AND NEW.state = 'payer_decided' THEN
        SELECT a.status INTO review FROM public.approvals a
        WHERE a.case_id = NEW.id AND a.kind = 'cost' ORDER BY a.id DESC LIMIT 1;
        IF review IS DISTINCT FROM 'approved' THEN
            RAISE EXCEPTION 'case % goes back to booking only once the owner approves (%)',
                NEW.id, coalesce(review, 'none');
        END IF;
    END IF;
    -- D43: a case handed to a person goes back to booking only on the team's recorded
    -- approval, with the payer and estimate it set, and never past the owner's limit.
    IF OLD.state = 'escalated' AND NEW.state = 'payer_decided' THEN
        IF NEW.payer IS NULL OR NEW.estimated_cost_eur IS NULL THEN
            RAISE EXCEPTION 'case % needs a payer and an estimate to go on', NEW.id;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM public.escalations e
            WHERE e.case_id = NEW.id AND e.decision = 'approved' AND e.decided_by = 'team'
              AND e.payer = NEW.payer AND e.estimate_eur = NEW.estimated_cost_eur
        ) THEN
            RAISE EXCEPTION 'case % goes on only with the team''s recorded approval', NEW.id;
        END IF;
        SELECT p.approval_threshold_eur INTO threshold
        FROM public.contracts c JOIN public.properties p ON p.id = c.property_id
        WHERE c.id = NEW.contract_id;
        IF NEW.payer = 'owner' AND NEW.estimated_cost_eur > threshold THEN
            RAISE EXCEPTION 'above the owner''s limit (% > %): the owner must approve it',
                NEW.estimated_cost_eur, threshold;
        END IF;
    END IF;
    IF OLD.state = 'escalated' AND NEW.state = 'pending_owner_approval'
       AND (NEW.payer IS DISTINCT FROM 'owner' OR NEW.estimated_cost_eur IS NULL) THEN
        RAISE EXCEPTION 'only a cost the owner pays, with an estimate, goes to the owner';
    END IF;
    IF NEW.state = 'confirmed' THEN
        SELECT p.approval_threshold_eur INTO threshold
        FROM public.contracts c JOIN public.properties p ON p.id = c.property_id
        WHERE c.id = NEW.contract_id;
        -- An approved review is the owner agreeing to pay this amount, so it counts as well.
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

-- A hand-off is no longer final, but handing a case over still releases its visit, as before:
-- the case goes back to booking only after the team's decision.
CREATE OR REPLACE FUNCTION release_bookings_on_close() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.state <> OLD.state AND (NEW.state = 'escalated'
       OR (SELECT st.is_final FROM public.case_states st WHERE st.state = NEW.state)) THEN
        UPDATE public.bookings SET status = 'cancelled'
        WHERE case_id = NEW.id AND status <> 'cancelled';
    END IF;
    RETURN NULL;
END $$;
