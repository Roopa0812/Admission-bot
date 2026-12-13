# Phase 6, step 2, fix 3 (English only)

What the blind set `eval/fresh2.jsonl` found (router with the model: 50% exact, 1 confidently wrong):

| Miss | Cause | Fix |
|---|---|---|
| "how much do I need to pay per year..." / "what will I pay for a single ac room" | bare word `pay` blocked every fee question | an amount question ("how much / what will I ... pay") becomes "how much"; "how do I pay", "pay online", "can I pay later" still run no tool |
| "...for civil under merit **seat**" | `seat` ran the seat tool | "merit / management / nri seat" is read as the quota; "seats" still means the count |
| "can I get a seat in ECE ... if my rank is low" (confidently wrong) | `seat` ran the seat tool for a chance question | chance / eligibility wording (can I get, chances, eligible, cutoff, my rank, if my ...) = no tool, and the model is not asked |
| "when does registration for applications begin" | model was right, evidence check dropped the event | "applications begin" added to the rules and to the evidence aliases |

Rules-only scores after the fix (fresh2 is now used for fixing, so its number is optimistic):
46-set 93.5% (misses only the Tamil/Hindi q42, q43, q46), fresh 100%, fresh2 70%, 0 confidently wrong.

Not fixed on purpose: "by what date should I submit my application" (the model picks the right
tool, but "submit" is ambiguous: it could also mean the opening date, so the argument stays
dropped and the applicant sees all dates).

Next honest check: write `eval/fresh3.jsonl` (10 NEW English questions, same format) and run it
ONCE. Do not tune the rules to it.
