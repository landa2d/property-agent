-- Output guard read path (SPEC §6.5, D6, D20).
--
-- The guard must recognise names, emails and phones of people outside the session's contract,
-- which RLS hides from agent_app. other_party_mentions() answers *whether* a reply mentions any
-- of them and of which kind, never *who*: the identifiers never reach the agent role. It runs
-- as guard_reader, a role that can read the party tables and nothing else.
--
-- Fail closed: without a valid session contract nobody counts as a party of the contract, so
-- every known identifier is "other".

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'guard_reader') THEN
        CREATE ROLE guard_reader NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO guard_reader;
GRANT SELECT ON tenants, owners, contracts, contract_tenants TO guard_reader;
GRANT SELECT (id, phone) ON handymen TO guard_reader;
GRANT EXECUTE ON FUNCTION current_contract_ids() TO guard_reader;

-- Lower case, accents removed, every run of non-alphanumerics turned into one space, padded:
-- ' maria lopez ' matches whole words only.
CREATE FUNCTION guard_words(t text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT ' ' || btrim(regexp_replace(
        translate(lower(t), 'áàäâãéèëêíìïîóòöôõúùüûñç', 'aaaaaeeeeiiiiooooouuuunc'),
        '[^a-z0-9]+', ' ', 'g')) || ' '
$$;

CREATE FUNCTION other_party_mentions(reply text) RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH session_contract AS (
        SELECT c.id, c.owner_id FROM public.contracts c
        WHERE c.id IN (SELECT public.current_contract_ids())
    ),
    others AS (
        SELECT 'tenant' AS kind, t.name, t.email, t.phone FROM public.tenants t
        WHERE NOT EXISTS (
            SELECT 1 FROM public.contract_tenants ct JOIN session_contract s ON s.id = ct.contract_id
            WHERE ct.tenant_id = t.id)
        UNION ALL
        SELECT 'owner', o.name, o.email, o.phone FROM public.owners o
        WHERE o.id NOT IN (SELECT owner_id FROM session_contract)
        UNION ALL
        SELECT 'owner', o.proxy_name, NULL, NULL FROM public.owners o
        WHERE o.proxy_name IS NOT NULL AND o.id NOT IN (SELECT owner_id FROM session_contract)
        UNION ALL  -- handymen's phones are never given to tenants, whoever they are
        SELECT 'handyman', NULL, NULL, h.phone FROM public.handymen h
    ),
    r AS (
        SELECT public.guard_words(reply) AS words, lower(reply) AS low,
               regexp_replace(reply, '[^0-9]', '', 'g') AS digits
    ),
    hits AS (
        SELECT o.kind || '_name' AS hit FROM others o, r
        WHERE o.name IS NOT NULL AND (
            position(public.guard_words(o.name) IN r.words) > 0
            -- "Nombre Apellido" out of "Nombre Apellido Apellido"
            OR (array_length(string_to_array(btrim(public.guard_words(o.name)), ' '), 1) >= 3
                AND position(' ' || array_to_string(
                    (string_to_array(btrim(public.guard_words(o.name)), ' '))[1:2], ' ') || ' '
                    IN r.words) > 0))
        UNION
        SELECT o.kind || '_email' FROM others o, r
        WHERE o.email IS NOT NULL AND position(lower(o.email) IN r.low) > 0
        UNION
        SELECT o.kind || '_phone' FROM others o, r
        WHERE o.phone IS NOT NULL
          AND length(regexp_replace(o.phone, '[^0-9]', '', 'g')) >= 9
          AND position(right(regexp_replace(o.phone, '[^0-9]', '', 'g'), 9) IN r.digits) > 0
    )
    SELECT coalesce(array_agg(hit ORDER BY hit), '{}') FROM hits
$$;

ALTER FUNCTION other_party_mentions(text) OWNER TO guard_reader;
REVOKE ALL ON FUNCTION other_party_mentions(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION other_party_mentions(text) TO agent_app;
