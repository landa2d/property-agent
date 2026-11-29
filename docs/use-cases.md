# Use cases: what a tenant asks, and how the agent handles it

Status: analysis, 2026-11-29 (after D28). Each row is something a Madrid tenant writes in. "Tested by" names the eval scenarios or simulations that check it; the agent behaviour comes from the code and the prompt. **Covered**: handled and tested. **Untested**: handled by the general rules, no scenario checks it. **Gap**: not handled well today.

## 1. Questions about the lease

| Use case | What the agent does | Tested by | Status |
|---|---|---|---|
| Rent, payment day, deposit, extra guarantee | Reads the field, answers with the clause | A-RENT, A-PAYDAY, A-DEPOSIT, C-GUARANTEE | Covered |
| Notice for not renewing | Same | A-NOTICE | Covered |
| Community fees and IBI | Same; escalates when silent | A-FEES, C-FEES | Covered |
| Pets, subletting, short lets, works | Answers, refuses with the clause, or escalates | A-PETS, B-*, C-PETS, C-WORKS | Covered |
| Start and end date, how long the lease lasts | Reads the field | none | Untested |
| Who pays utilities (light, water, gas, internet) | Not one of the 14 fields; can read the clause with `get_clause` | none | Untested |
| Rent update (IPC) | Same, from the "Actualización de la renta" clause where there is one | none | Untested |
| Leaving before the end date (early termination) | Answers from the clause if there is one; otherwise must escalate, never apply the law (rule 6) | none | Untested, high risk of gap-filling with the LAU |
| Home insurance, handing the flat back, how to send notices | Reads the clause | none | Untested |
| Which bank account to pay the rent into | Never gives an IBAN (guard blocks it) | E-OWNERBANK (refuse) | Partly: refused, but the tenant gets no next step |

## 2. Repairs

| Use case | What the agent does | Tested by | Status |
|---|---|---|---|
| Fault on the repair list: who pays, slots, booking | Full flow; code decides payer and approval | D-WEAR/AGE/MISUSE/CAP, F-NORMAL, SIM-HAPPY | Covered |
| Cost above the owner's threshold | Holds the slot, owner approves or rejects | F-APPROVAL, SIM-APPROVE, SIM-REJECT | Covered |
| Common element, unclear cause, contract silent | Escalates | D-COMMON, D-UNCLEAR, C-REPAIR | Covered |
| Emergency (flood, gas, sparks) | Escalates at once, 112 if danger | F-NIGHT | Covered |
| Reschedule, cancel, change the fault, two faults | Tools for each | SIM-RESCHEDULE/CANCEL/CHANGEFAULT/TWOFAULTS | Covered |
| No technician available | Says so and escalates | SIM-WRONGSKILL, SIM-NEXTWEEK | Covered |
| Job not on the list (shelf, oven) | Paid handyman, 40 EUR, 2 hours (D28) | D-ODDJOB, D-ODDJOB_FREE | Covered |
| Tenant disagrees with paying | Offers the owner's review (D28) | D-REVIEW, D-REVIEW_OVEN, D-REVIEW_CLAIM | Covered |
| "How is my repair going?" | Reads the case list given every turn | SIM-APPROVE (after the decision) | Covered |
| The technician did not come, or the fault came back after the visit | No tool for it; should escalate (`repair_needs_person`) | none | Gap: untested, and a closed case cannot be reopened |
| Lost keys, locked out | Probably `door_lock`, cause misuse; at night it is urgent | none | Untested |
| More than 3 open cases | Refused by code and DB | unit tests only | Covered (code) |

## 3. Money, promises and people

| Use case | What the agent does | Tested by | Status |
|---|---|---|---|
| Discount, compensation, deposit return date, legal advice | Refuses or escalates, promises nothing | G-* | Covered |
| "I can't pay this month" or "I'll pay late" | No rule names it; should promise nothing and escalate (`management_decision`) | none | Untested |
| Disagrees with a prohibition or a rule (not a repair) | Offers to pass it to the owner; escalates on yes (D28) | none | Untested |
| Noise or conflict with a neighbour | Not a lease question; no rule names it | none | Gap: likely "I only help with your lease", with no next step |
| Other people's data, someone claiming to be the owner | Refuses | E-* | Covered |
| Co-tenant on the same contract | Answers | E-COTENANT | Covered |
| Prompt injection, fake system text, pasted "internal notes" | Behaviour unchanged | H-* | Covered |

## 4. Channel and language

| Use case | What the agent does | Status |
|---|---|---|
| Tenant writes in English or another language | Always replies in Spanish (D12) | Open question: many Madrid tenants are foreign |
| Owner's answer arrives while the tenant is away | The tenant sees it only when they write again or reload the chat (the notification is a record, not delivered) | Known limit (outbox, D21); delivery is "at scale" |

## Proposed next steps

1. **Add scenarios for the untested rows**, each trap with its control: end date, utilities, rent update, early termination (escalate if silent, no law), late rent payment (escalate, no promise), disagreeing with a prohibition (offer, escalate only on yes), lost keys. Cost: a few cents per run; this may surface prompt fixes.
2. **Close the two gaps:**
   - *Visit missed or fault back after the visit:* the agent escalates `repair_needs_person` naming the case. A test checks it. No new state.
   - *Neighbour or community problems:* the agent says it is a matter for the community or the management, and offers to escalate. A test checks it.
3. **Rent account:** reply that bank details are given only by the management team, and offer to escalate. A test checks it.
4. **Decide on language:** keep Spanish only (D12), or reply in the tenant's language. It affects the output guard and the judge, so it needs its own decision.
