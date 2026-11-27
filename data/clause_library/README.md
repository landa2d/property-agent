# Clause library

Authored clause wordings the generator renders into contracts (D2 option C).

- One file per clause kind. Kinds with `variants` are addressed as `kind/variant/wording`
  (e.g. `pets/prohibited/b`); kinds without variants as `kind/wording` (e.g. `rent/a`).
- `value` on a variant is the part of the field value that the wording fixes; the seed's value
  must match it. `status: ambiguous` marks deliberately ambiguous wordings (seed value is null).
- Text is a Jinja template. Paragraphs are separated by a blank line.
- `[[field]]...[[/field]]` marks the verbatim quote that supports a field. A marker must stay
  inside one paragraph. Markers are removed from the rendered text.
- Context: `owner`, `tenants`, `prop`, `signed`, `annex_signed`, `t` (the seed terms).
  Filters: `words`, `eur`, `eur_words`, `date_long`, `date_num`, `date_words`, `names`.
- Wordings are in Spanish (D12): the parties are always "PARTE ARRENDADORA" and "PARTE ARRENDATARIA".
