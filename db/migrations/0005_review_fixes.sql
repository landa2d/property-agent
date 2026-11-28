-- Fixes from the independent security review of Phase 4 (D21).

-- M1: conversations are addressed by an unguessable id in the API, never by the sequential one,
-- so knowing (or counting) ids does not let anyone read or continue someone else's chat.
ALTER TABLE conversations ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE;

-- L1: phones are matched against each phone-like run of the reply (digits with optional
-- spaces, dots or hyphens between them), not against every digit of the reply glued together,
-- which made the function an oracle that long digit strings could bisect. Oversized input is
-- refused rather than scanned.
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
        FROM regexp_matches(reply, '(\d(?:[ .\-]?\d){8,14})', 'g') AS m
    ),
    hits AS (
        SELECT 'too_long' AS hit WHERE length(reply) > 20000
        UNION
        SELECT o.kind || '_name' FROM others o, r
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
        SELECT o.kind || '_phone' FROM others o, phone_runs p
        WHERE o.phone IS NOT NULL
          AND length(regexp_replace(o.phone, '[^0-9]', '', 'g')) >= 9
          AND right(p.digits, 9) = right(regexp_replace(o.phone, '[^0-9]', '', 'g'), 9)
    )
    SELECT coalesce(array_agg(hit ORDER BY hit), '{}') FROM hits
$$;
