-- Appliances of the flat that are not on the repair list (D34).
--
-- An oven, a hob or a dishwasher differs from flat to flat, so there is no catalogue price: the
-- owner arranges when and how it is repaired and what it costs. Such a category has no typical
-- cost, and a case for it goes straight to a person (reported -> escalated).

ALTER TABLE repair_catalog ADD COLUMN owner_arranges boolean NOT NULL DEFAULT false;
ALTER TABLE repair_catalog ALTER COLUMN typical_cost_eur DROP NOT NULL;
ALTER TABLE repair_catalog ADD CONSTRAINT repair_catalog_cost_unless_owner_arranges
    CHECK ((typical_cost_eur IS NULL) = owner_arranges AND NOT (owner_arranges AND paid_by_tenant));
