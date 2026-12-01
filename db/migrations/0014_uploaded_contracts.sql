-- Leases added from the screens (D37).
--
-- A contract uploaded as a PDF and extracted on the spot is stored like any other, with its own
-- source so the screens and the audit can tell it apart from the seeds.
ALTER TABLE contracts DROP CONSTRAINT contracts_source_check;
ALTER TABLE contracts ADD CONSTRAINT contracts_source_check
    CHECK (source IN ('seed', 'extracted', 'uploaded'));

-- The database screen lists the handymen and each contract's extracted terms. web_reader stays
-- read-only (D26); the agent's own grants do not change. Handymen's phones stay out: the guard
-- never lets a tenant see them, and the screen is one click from the chat (no login).
GRANT SELECT ON contract_terms TO web_reader;
GRANT SELECT (id, name, skills, zones) ON handymen TO web_reader;
