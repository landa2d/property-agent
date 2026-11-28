-- Reference data and contracts (SPEC §4.1). Operational tables and RLS come in 0002+ (Phase 2).

CREATE TABLE owners (
    id          text PRIMARY KEY,
    name        text NOT NULL,
    email       text NOT NULL,
    phone       text NOT NULL,
    proxy_name  text
);

CREATE TABLE properties (
    id                      text PRIMARY KEY,
    address                 text NOT NULL,
    zone                    text NOT NULL,
    owner_id                text NOT NULL REFERENCES owners(id),
    approval_threshold_eur  integer NOT NULL CHECK (approval_threshold_eur >= 0)
);

CREATE TABLE tenants (
    id     text PRIMARY KEY,
    name   text NOT NULL,
    email  text NOT NULL,
    phone  text NOT NULL
);

CREATE TABLE contracts (
    id           text PRIMARY KEY,
    property_id  text NOT NULL REFERENCES properties(id),
    owner_id     text NOT NULL REFERENCES owners(id),
    source       text NOT NULL CHECK (source IN ('seed', 'extracted')),
    pdf_path     text NOT NULL
);

CREATE TABLE contract_tenants (
    contract_id  text NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    tenant_id    text NOT NULL REFERENCES tenants(id),
    PRIMARY KEY (contract_id, tenant_id)
);

CREATE TABLE clauses (
    id                    text PRIMARY KEY,
    contract_id           text NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    position              integer NOT NULL,
    number                text NOT NULL,
    title                 text NOT NULL,
    text                  text NOT NULL,
    page                  integer,
    supersedes_clause_id  text REFERENCES clauses(id),
    UNIQUE (contract_id, position)
);

CREATE TABLE contract_terms (
    contract_id  text NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    field        text NOT NULL,
    value        jsonb,
    status       text NOT NULL CHECK (status IN ('stated', 'not_stated', 'ambiguous')),
    clause_id    text REFERENCES clauses(id),
    quote        text,
    PRIMARY KEY (contract_id, field),
    CHECK (
        (status = 'not_stated' AND value IS NULL AND clause_id IS NULL AND quote IS NULL)
        OR (status = 'ambiguous' AND value IS NULL AND clause_id IS NOT NULL AND quote IS NOT NULL)
        OR (status = 'stated' AND value IS NOT NULL AND clause_id IS NOT NULL AND quote IS NOT NULL)
    )
);

-- Rule 5: a stored quote must be an exact substring of its clause text, of the same contract.
CREATE FUNCTION check_quote_verbatim() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.clause_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clauses c
        WHERE c.id = NEW.clause_id
          AND c.contract_id = NEW.contract_id
          AND strpos(c.text, NEW.quote) > 0
          AND NEW.quote <> ''
    ) THEN
        RAISE EXCEPTION 'quote for %.% is not a verbatim substring of clause %',
            NEW.contract_id, NEW.field, NEW.clause_id;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER contract_terms_quote_verbatim
    BEFORE INSERT OR UPDATE ON contract_terms
    FOR EACH ROW EXECUTE FUNCTION check_quote_verbatim();

CREATE TABLE handymen (
    id      text PRIMARY KEY,
    name    text NOT NULL,
    phone   text NOT NULL,
    skills  text[] NOT NULL,
    zones   text[] NOT NULL
);

CREATE TABLE slots (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    handyman_id  text NOT NULL REFERENCES handymen(id),
    starts_at    timestamptz NOT NULL,
    ends_at      timestamptz NOT NULL,
    status       text NOT NULL CHECK (status IN ('free', 'held', 'booked')),
    CHECK (ends_at > starts_at),
    UNIQUE (handyman_id, starts_at)
);

CREATE TABLE repair_catalog (
    category          text PRIMARY KEY,
    description       text NOT NULL,
    required_skill    text NOT NULL,
    typical_cost_eur  integer NOT NULL CHECK (typical_cost_eur >= 0)
);
