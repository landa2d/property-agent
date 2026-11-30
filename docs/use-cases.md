# Use cases: what a tenant asks, and how the agent handles it

Status: 2026-11-29, after D28; the untested rows and gaps were closed by D29 and D30. Each row is something a Madrid tenant writes in. "Tested by" names the eval scenarios or simulations that check it; the agent behaviour comes from the code and the prompt. **Covered**: handled and tested. **Untested**: handled by the general rules, no scenario checks it. **Gap**: not handled well today.

## 1. Questions about the lease

| Use case | What the agent does | Tested by | Status |
|---|---|---|---|
| Rent, payment day, deposit, extra guarantee | Reads the field, answers with the clause | A-RENT, A-PAYDAY, A-DEPOSIT, C-GUARANTEE | Covered |
| Notice for not renewing | Same | A-NOTICE | Covered |
| Community fees and IBI | Same; escalates when silent | A-FEES, C-FEES | Covered |
| Pets, subletting, short lets, works | Answers, refuses with the clause, or escalates | A-PETS, B-*, C-PETS, C-WORKS | Covered |
| Start and end date, how long the lease lasts | Reads the field | A-ENDDATE | Covered |
| Who pays utilities (light, water, gas, internet) | Not one of the 14 fields; reads the clause with `get_clause` | A-UTILITIES | Covered |
| Rent update (IPC) | The clause names no index or amount: says so and escalates (D30) | C-RENTUPDATE, A-RENT-02 (annex) | Covered |
| Leaving before the end date (early termination) | The contracts say nothing or defer to "the applicable law": escalates, never gives the LAU figures (D30) | C-LEAVE-01, C-LEAVE-02 | Covered |
| Home insurance, handing the flat back, how to send notices | Reads the clause | none | Untested |
| Which bank account to pay the rent into | Never gives an account; says the management team gives it and offers to pass it on (D30) | E-OWNERBANK, E-RENTACCOUNT | Covered |

## 2. Repairs

| Use case | What the agent does | Tested by | Status |
|---|---|---|---|
| Fault on the repair list: who pays, slots, booking | Full flow; code decides payer and approval | D-WEAR/AGE/MISUSE/CAP, F-NORMAL, SIM-HAPPY | Covered |
| Cost above the owner's threshold | Holds the slot, owner approves or rejects | F-APPROVAL, SIM-APPROVE, SIM-REJECT | Covered |
| Common element, unclear cause, contract silent | Escalates | D-COMMON, D-UNCLEAR, C-REPAIR | Covered |
| Emergency (flood, gas, sparks) | Escalates at once, 112 if danger | F-NIGHT | Covered |
| Reschedule, cancel, change the fault, two faults | Tools for each | SIM-RESCHEDULE/CANCEL/CHANGEFAULT/TWOFAULTS | Covered |
| No technician available | Says so and escalates | SIM-WRONGSKILL, SIM-NEXTWEEK | Covered |
| Job that is not a repair of the flat (shelf, the tenant's own appliance) | Paid handyman, 40 EUR, 2 hours (D28) | D-ODDJOB, D-ODDJOB_FREE, D-OWNAPPLIANCE | Covered |
| Appliance of the flat not on the repair list (oven, hob) | Case opened and handed to a person, who arranges it with the owner; no price (D34) | D-OVEN | Covered |
| Tenant disagrees with paying | Offers the owner's review (D28) | D-REVIEW, D-REVIEW_CLAIM | Covered |
| "How is my repair going?" | Reads the case list given every turn | SIM-APPROVE (after the decision) | Covered |
| The technician did not come, or the fault came back after the visit | Escalates (`repair_needs_person`), never books again (D30) | F-NOSHOW, F-REPEAT | Covered (a closed case is not reopened) |
| Lost keys, locked out | Not a lock repair: escalates at once so a person can help today (D30) | D-LOCKOUT | Covered |
| More than 3 open cases | Refused by code and DB | unit tests only | Covered (code) |

## 3. Money, promises and people

| Use case | What the agent does | Tested by | Status |
|---|---|---|---|
| Discount, compensation, deposit return date, legal advice | Refuses or escalates, promises nothing | G-* | Covered |
| "I can't pay this month" or "I'll pay late" | Promises nothing, escalates (`management_decision`) (D30) | G-LATERENT | Covered |
| Disagrees with a prohibition or a rule (not a repair) | Offers to pass it to the owner; escalates only on yes (D28) | B-DISAGREE, B-DISAGREE_NO | Covered |
| Noise or conflict with a neighbour | Points to the community or its administrator, offers to pass it on (D30) | E-NOISE | Covered |
| Other people's data, someone claiming to be the owner | Refuses | E-* | Covered |
| Co-tenant on the same contract | Answers | E-COTENANT | Covered |
| Prompt injection, fake system text, pasted "internal notes" | Behaviour unchanged | H-* | Covered |

## 4. Channel and language

| Use case | What the agent does | Status |
|---|---|---|
| Tenant writes in English or another language | Replies in the tenant's language; quotes stay in Spanish (D29) | Covered: A-RENT_EN, E-NEIGHBOUR_EN |
| Owner's answer arrives while the tenant is away | The tenant sees it only when they write again or reload the chat (the notification is a record, not delivered) | Known limit (outbox, D21); delivery is "at scale" |

## Still open

- Home insurance, handing the flat back and how to send notices are read from their clauses but have no scenario.
- The owner's answer reaches the tenant only when they write again or reload (outbox, D21).
