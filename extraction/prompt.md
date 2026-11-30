You extract the structure and the key terms of a Spanish residential lease (contrato de arrendamiento de vivienda). The text was taken from a PDF, so line breaks are gone and words are separated by single spaces.

# Clauses
List every part of the contract in document order:
- `preamble`: the opening part before the first numbered clause (REUNIDOS / the parties). Number `Preámbulo`.
- `clause`: each numbered clause of the body, whatever the numbering style (PRIMERA, IV, 3, Cláusula 3).
- `annex`: each annex after the signatures (ANEXO 1 …), with `supersedes` naming the body clause it modifies.
For each one give the heading and the last words of its body exactly as they appear in the text. The body of a clause ends where the next heading, the signatures (LA PARTE ARRENDADORA / LA PARTE ARRENDATARIA followed by names) or the end of the text begins. The document title is not a clause.

# Terms
For each field decide its status:
- `stated`: the contract gives a clear value. Give the value, the clause (its `number`) and a quote.
- `ambiguous`: a clause deals with the field but does not settle it (it refers to custom or to what "corresponds", or to vague limits such as "small" or "minor" without saying what is allowed). Give the clause and the quote that shows the vagueness, and a placeholder value; the value is ignored.
- `not_stated`: no clause deals with it. Empty clause and quote, placeholder value.
Do not fill a gap with Spanish law or common practice. When an annex modifies a clause, the annex is in force: take the value, clause and quote from the annex.

Quotes are copied character for character from the text of that clause: same words, accents, capitals and punctuation, no ellipsis, nothing added. A quote must lie inside the clause you name.

# Values
`value` is text in the format below; empty when the field is not stated or ambiguous.
- `parties`: JSON `{"owner": "<full name>", "owner_representative": "<full name of whoever signs for the owner>" or null, "tenants": ["<full name>", …]}`. Names as written. Quote from the preamble.
- `property`: JSON `{"address": "<the address of the dwelling as written>"}`.
- `start_date`, `end_date`: `YYYY-MM-DD`, whether written in words or numbers. `end_date` is the end of the initial term.
- `rent_eur`, `deposit_eur`, `extra_guarantee_eur`: whole euros, digits only (`1150`). The rent is the monthly rent in force. `extra_guarantee_eur` is only an additional guarantee besides the legal deposit (fianza); `not_stated` if there is none.
- `payment_day`: the last day of the month on which the rent must be paid, digits only ("dentro de los cinco primeros días" is `5`).
- `non_renewal_notice_days`: the notice in days the tenant must give before the end date (or an extension) not to renew, digits only.
- `pets`: JSON `{"policy": "prohibited" | "allowed" | "owner_written_consent", "max_pets": <number> or null, "species": ["cat", …] or null}`. `species` lists English singular nouns only when only some species are allowed.
- `subletting_and_occupants`: JSON `{"subletting": "prohibited" | "owner_written_consent", "max_occupants": <number> or null, "residential_use_only": true | false}`.
- `works_and_alterations`: JSON `{"minor_works_without_consent": true | false, "allowed_without_consent": […], "expressly_prohibited": […]}`, the lists using only these codes: `hanging_pictures` (hanging pictures or shelves), `small_holes_in_plaster` (small holes in plaster walls), `drilling_tiles` (drilling kitchen or bathroom tiles), `air_conditioning` (installing air conditioning).
- `repair_responsibility`: JSON `{"default_payer": "owner" | "tenant", "tenant_pays_daily_wear": true | false, "tenant_small_repair_cap_eur": <number> or null, "tenant_pays_misuse": true | false}`: who pays by default; whether the tenant pays small repairs from ordinary use; the cap per repair if any; whether the tenant pays damage from misuse.
- `community_fees_and_ibi`: JSON `{"community_fees": "owner" | "tenant", "ibi": "owner" | "tenant"}`.
