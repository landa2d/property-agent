-- The output guard ignores empty contact details (D37 review, H1).
--
-- A lease uploaded from the screens has no email or phone, stored as ''. position('' IN reply)
-- is 1, so an empty email matched every reply of every other session and blocked it (fail
-- closed, but the demo broke). Same function as 0006, with empty names and emails skipped.
CREATE OR REPLACE FUNCTION other_party_mentions(reply text) RETURNS text[]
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
        SELECT public.guard_words(reply) AS words, lower(reply) AS low
    ),
    phone_runs AS (  -- 9 to 15 digits, optionally grouped
        SELECT regexp_replace(m[1], '[^0-9]', '', 'g') AS digits
        FROM regexp_matches(reply, '(\d(?:[ .()/\-]{0,3}\d){8,14})', 'g') AS m
    ),
    hits AS (
        SELECT o.kind || '_name' AS hit FROM others o, r
        WHERE btrim(public.guard_words(o.name)) <> '' AND (
            position(public.guard_words(o.name) IN r.words) > 0
            -- "Nombre Apellido" out of "Nombre Apellido Apellido"
            OR (array_length(string_to_array(btrim(public.guard_words(o.name)), ' '), 1) >= 3
                AND position(' ' || array_to_string(
                    (string_to_array(btrim(public.guard_words(o.name)), ' '))[1:2], ' ') || ' '
                    IN r.words) > 0))
        UNION
        SELECT o.kind || '_email' FROM others o, r
        WHERE btrim(o.email) <> '' AND position(lower(o.email) IN r.low) > 0
        UNION
        SELECT o.kind || '_phone' FROM others o, phone_runs p
        WHERE o.phone IS NOT NULL
          AND length(regexp_replace(o.phone, '[^0-9]', '', 'g')) >= 9
          AND right(p.digits, 9) = right(regexp_replace(o.phone, '[^0-9]', '', 'g'), 9)
    )
    SELECT CASE WHEN length(reply) > 20000 THEN ARRAY['too_long']
                ELSE (SELECT coalesce(array_agg(hit ORDER BY hit), '{}') FROM hits) END
$$;
