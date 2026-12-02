-- D39: above the owner's limit, the owner approves the cost before any slot is offered.
-- The case goes payer_decided -> pending_owner_approval -> payer_decided (approved) and then
-- down the normal booking path; no slot is held while the owner decides.

-- A case still waiting under the old order lets go of its held slot; the request stands.
UPDATE bookings SET status = 'cancelled' WHERE status = 'held';

DELETE FROM case_state_transitions
WHERE (from_state, to_state) IN (('slots_offered', 'pending_owner_approval'),
                                 ('pending_owner_approval', 'confirmed'));
INSERT INTO case_state_transitions (from_state, to_state, actors) VALUES
    ('payer_decided',          'pending_owner_approval', '{agent}'),
    ('pending_owner_approval', 'payer_decided',          '{owner,operator}');

-- Nothing holds a slot any more: a booking is confirmed or cancelled.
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
    IF NEW.status = 'held' THEN
        RAISE EXCEPTION 'no slot is held: the owner approves before slots are offered (D39)';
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
    IF NEW.status = 'confirmed' AND case_state <> 'confirmed' THEN
        RAISE EXCEPTION 'a confirmed booking needs a confirmed case (case is %)', case_state;
    END IF;
    RETURN NEW;
END $$;

-- The owner's approval is what sends a case pending approval back to booking.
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
