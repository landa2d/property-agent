# Seeds (ground truth)

All data is synthetic. Emails use the reserved `example.com` domain; phone numbers use the
fictitious `+34 600 000 xxx` range; street names are invented.

- `owners.yaml`, `tenants.yaml`, `properties.yaml`: parties and properties.
- `handymen.yaml`: skills, zones and a weekly slot pattern, materialised by `calendar.yaml`.
- `repair_catalog.yaml`: repair categories with the skill and typical cost (the cost estimate
  comes from here, never from the model or the tenant).
- `contracts/c_NN.yaml`: one seed per lease. `terms` are the ground-truth values; a field left
  out is `not_stated`; a field listed in `ambiguous` has a deliberately ambiguous clause.
  `clauses` picks wordings from `data/clause_library/` in document order.

`make data` renders each seed to `data/contracts/c_NN.pdf` and `c_NN.json` (resolved clauses
and terms with verbatim quotes).
