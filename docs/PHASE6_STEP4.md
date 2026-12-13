# Phase 6, step 4: answering from the admission database

Fee, seat, date and hostel questions are now answered exactly from the database, when an approved
tool fits. Everything else behaves as before.

## How a question flows

    question
      -> router (keyword rules, then the model for Tamil/Hindi)          app/tools/router.py
      -> ONE fixed read-only query, as the read-only role                 app/tools/executor.py
      -> answer text from templates, no model involved                    app/tools/format.py
      -> shown with the source "Admission database > Tuition fees"        app/services/tool_answers.py

If any step has nothing to offer, or fails, the question goes to the documents exactly as before.

## When the database answers (all must be true)

1. `TOOLS_DB_PASSWORD` is set (`python -m scripts.enable_tools_login --write-env .env`).
2. The tenant's settings contain `database_tools: true` (`python -m scripts.load_demo_data` sets it
   for Demo College; staff edits in the dashboard keep it).
3. The router chose a tool, the tool has the arguments it needs, and rows came back.

## What the bot says when something is missing

| Question | Answer |
|---|---|
| fee with a programme and quota | that one fee |
| fee with a programme only | every quota of that programme |
| fee with no programme ("What is the fee?") | documents |
| seats with no programme | all programmes |
| a date with no event | documents |
| hostel fee with no room type | all room types |
| "Can I get a seat if my rank is low?" | documents (a chance is never a database fact) |
| follow-ups like "and for ECE?" | documents (they already handle follow-ups) |

NRI fees show as `USD 6,000`; rupees use Indian grouping (`₹1,10,000`). Answers are English.

## Safety

- No SQL text exists in the code: queries are built from the table definitions, values are bind
  parameters, and every value is first checked against the tool catalog's closed lists.
- Two locks on tenant data: each query filters on `tenant_id`, and Postgres row-level security
  (step 3) shows the role one tenant's rows only.
- The question text is never logged.
- A database error, a wrong password or a stopped database never reaches the applicant: the chat
  answers from the documents.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `TOOLS_DB_PASSWORD` | empty (off) | set by `enable_tools_login` |
| `TOOLS_MODEL_ROUTING` | `true` | `false` = rules only: instant, Tamil/Hindi use the documents |

Speed: about 1 in 5 questions asks the model which tool to use (about 1.3 s on CPU, longer the first
time after the model unloads). The answer itself needs no model.

## Try it

    docker compose up -d --build
    docker compose exec app python -m scripts.load_demo_data
    # open http://localhost:8000/chat?key=<site key> and ask:
    #   What is the tuition fee for CSE under merit?
    #   How many seats are there in ECE?
    #   When is management quota counselling?
    #   How much is the single AC room?
    #   How do I apply?                      <- no tool: answered from the documents as before
