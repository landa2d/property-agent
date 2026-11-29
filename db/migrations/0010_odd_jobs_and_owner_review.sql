-- Paid odd jobs and the owner's review of who pays (D28).
--
-- An odd job is a catalogue entry that is not a repair: the contract's repair split does not
-- apply, the tenant pays the catalogue price, so the case needs no fault cause. A tenant who
-- disputes paying may ask the owner once per case to pay instead: an approval of kind 'payer'
-- moves the case to pending_owner_review, and the owner's decision moves it back to
-- payer_decided, with the owner as payer only if the owner agreed.

ALTER TABLE repair_catalog ADD COLUMN paid_by_tenant boolean NOT NULL DEFAULT false;

ALTER TABLE approvals
    ADD COLUMN kind text NOT NULL DEFAULT 'cost' CHECK (kind IN ('cost', 'payer')),
    ADD COLUMN reason text CHECK (length(reason) <= 1000);

INSERT INTO case_states (state, is_final) VALUES ('pending_owner_review', false);
INSERT INTO case_state_transitions (from_state, to_state, actors) VALUES
    ('payer_decided',        'pending_owner_review', '{agent}'),
    ('slots_offered',        'pending_owner_review', '{agent}'),
    ('pending_owner_review', 'payer_decided',        '{owner,operator}'),
    ('pending_owner_review', 'escalated',            '{agent,operator}'),
    ('pending_owner_review', 'cancelled',            '{agent,operator}');

-- The payer changes after it is decided only through the owner's review, and only to the owner.
CREATE OR REPLACE FUNCTION freeze_case_decisions() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF (NEW.conversation_id, NEW.contract_id, NEW.tenant_id, NEW.category, NEW.estimated_cost_eur)
       IS DISTINCT FROM
       (OLD.conversation_id, OLD.contract_id, OLD.tenant_id, OLD.category, OLD.estimated_cost_eur) THEN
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
    ) THEN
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
