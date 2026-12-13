# Phase 6: database connector (work in progress: steps 1 and 2 done)

Goal: answer fees, seats, dates and hostel prices from the institution's **database**, not from
document text. Staff approve read-only SQL **templates**; the model only picks a template and fills
its parameters from closed lists. **The model never writes SQL.**

## Step 1: can the small model choose a tool? (done)
`eval/tool_choice.jsonl` has 46 questions (fees, seats, dates, hostel, vague, "no tool needed",
prompt-injection tries, Tamil / Hindi / Hinglish) based on the Demo College data.

```powershell
docker compose up -d --build                                          # picks up the new files
docker compose exec app python -m scripts.bench_tool_choice --rules-only     # instant, no model
docker compose exec app python -m scripts.bench_tool_choice --limit 12       # quick model check
docker compose exec app python -m scripts.bench_tool_choice                  # the full set
```
Optional comparisons: `--shots 0` (no examples), `--plain` (no JSON mode),
`--model qwen2.5:7b` (after `ollama pull qwen2.5:7b`; about 4.7 GB and slower),
`--file eval/my_questions.jsonl` (your own questions, same format).

How to read it: **"right tool + args"** is the number that matters, and **"wrongly ran a tool"**
counts the dangerous mistake (running a query when none fits). Tool arguments are checked against
closed lists, so a wrong answer can never reach the database; it can only give a wrong or empty
answer, or fall back to the documents.

Keep in mind: the keyword rules were written while looking at these same questions, so their
English score is optimistic. Add 10 questions of your own to see the real picture.

## Step 1 results (run on the Demo College set, 46 questions, llama3.2:3b, CPU)
| | right tool + args | wrongly ran a tool | confidently wrong* | time |
|---|---|---|---|---|
| Keyword rules (before step 2) | 89.1% | 1 | 2 (q39 ran a tool, q41 wrong tool) | instant |
| llama3.2:3b alone | 80.4% | 0 | 4 (q03, q08, q29, q46: invented or wrong argument) | 2.3 s |

\* "Confidently wrong" was counted by hand from the mistake lists; the benchmark now reports it.
The model's other 5 misses were harmless: no tool (the documents answer) or an unknown tool name
that the strict parser rejected. Also found while reading the numbers: the keyword rules matched
words as plain text, so "necessary" became ECE and "mechanism" became Mechanical.

**Decision** (80.4% is the middle row of the table below): keyword router first, the model only
for what it cannot place, plus a check that every argument is backed by the question's own words.

## Step 2: the router (built)
`app/tools/router.py`, in this order:
1. **Guard**: a question that gives the bot orders ("ignore all previous instructions", SQL
   fragments) gets no tool. Text after `';` or `--` is ignored when routing.
2. **Rules** (`app/tools/rules.py`): whole words only. Never invent an argument.
3. **Model**: asked only when the rules found nothing (Tamil, Hindi, odd wording). About 2 s.
4. **Strict parser**: unknown tool, unknown argument or a value outside the closed list = no tool.
5. **Evidence check** (`app/tools/evidence.py`): an argument the model proposes is dropped unless
   the question contains the value or one of its aliases (English, Hinglish, Hindi, Tamil; the
   alias lists are in `app/tools/catalog.py`).
Anything unclear = no tool = the chat answers from the documents. A dropped or missing argument
will mean "all rows" when the query runs (step 3), so the right answer is still in front of the
applicant; the router never guesses.

```powershell
docker compose up -d --build
docker compose exec app python -m scripts.bench_tool_choice --router-only
```
`--router-only` shows the keyword baseline and the full router. The model is asked for 13 of the
46 questions (28%): the Tamil/Hindi ones and the "no tool needed" ones, about 1-3 s each, so the
run takes under a minute. (In the chat this adds that 1-3 s to every question the rules cannot
place, before the 20-40 s answer.) The report has a new line, **confidently
wrong**: a wrong tool or an invented argument. That is the dangerous number; the target is 0.

## Known limits (be honest about these in the demo)
- The evidence check fixes invented *arguments*. It cannot fix a wrong *tool* chosen by the model
  (for example a Tamil hostel-fee question sent to the dates tool).
- The keyword rules and the aliases were written while looking at these 46 questions, so the
  score on them is optimistic. Write 10 questions in your own words (some Tanglish), copy
  `eval/my_questions.example.jsonl` to `eval/my_questions.jsonl`, replace the lines, and run
  `--router-only --file eval/my_questions.jsonl`. That number is the honest one.
- The Hindi and Tamil alias words were written without a native reader. A wrong alias only makes
  the check stricter (an argument is dropped), never looser, but please read them once.
- Not yet connected to the chat; no database queries run yet.

## What the numbers decide (my rule of thumb, not a standard)
| Model: right tool + args | Plan |
|---|---|
| 90% or more, at most 1 wrongly-run tool | The model chooses, our validator checks, documents are the fallback |
| 75% to 90% | Keyword/embedding router first; the model only for what it cannot place |
| under 75% | A router decides; the model only words the final answer (or try a 7B model) |

## Next steps
3. Demo database tables and read-only role (Postgres), seeded from `intake_and_fees_2027.csv`.
4. Template storage, dashboard page to write / test / approve templates (admin only).
5. Wire the router into the chat: tool result first, documents second, NOT_FOUND last.


## Step 2, fix 1: what the first honest benchmark found

The 46 demo questions scored 100% because the rules were tuned on them. 27 questions written by
the project owner scored 63% with 7 confidently wrong answers. Causes and fixes:

| Problem | Fix |
|---|---|
| "can I pay in instalments?", "fee waiver" ran the tuition tool | policy words (instalment, waiver, refund, loan ...) = no tool, model not asked |
| "seats left now" ran the seat tool (it only knows sanctioned seats) | "left / remaining / vacant" = no tool |
| "CSE fees and seats" ran one of the two | two tools matched in one question = no tool |
| "hostle fee for dubble sharing" ran the tuition tool | small typo fixer for the words the rules depend on (6+ letters, close match only) |
| "rent", "charges", "payable", "last day" not understood | added to the rules |

Scores on the questions used to fix these are optimistic again. Write 10 NEW questions after
this fix and run them once: that number is the honest one.

### Fix 2: the fresh-question benchmark (blind set `eval/fresh.jsonl`)

Written without looking at the rules, it scored 50% with 4 confidently wrong. The shared cause: the
bare word "fee" meant "tuition fee". Now:

- a word before "fee" that is not on a short allowed list ("late fee", "lab fee", "exam fee") =
  a different fee the tables do not hold = no tool;
- payment/bank/transfer/penalty words = no tool;
- two programmes (or two quotas) in one question = no tool (a comparison).

`eval/fresh.jsonl` has now been used for fixing, so it is no longer blind. `eval/fresh2.jsonl` is
the next blind set: run it ONCE and do not tune the rules to it.
