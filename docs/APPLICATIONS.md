# Application form (Phase 7)

A visitor can press **Apply now** in the chat and fill in a guided, step-by-step form. Staff design
the form in the dashboard and review what arrives. The language model is **not** involved: the form
is fixed code, so personal data never reaches a prompt, the chat history or Ollama.

## What the visitor sees
1. A consent screen: the institution's consent text, how long the data is kept, and a tick box.
   **Nothing is saved before the box is ticked and "Start application" is pressed.**
2. One step at a time (Back / Next). Every Next saves the draft. Questions can appear only when an
   earlier answer asks for them (for example a visa number only for foreign students).
3. "Documents to keep ready": a checklist the visitor ticks. Nothing is uploaded or verified; it
   only helps the admissions team prepare.
4. A review page, then Submit. The visitor gets a reference such as `APP-K7M2QX` to quote later.
5. **Save and continue later** shows a private link. Whoever has the link can open the draft, so it
   is meant for the applicant only. **Delete my application** erases everything at any time, also
   after submitting (in the same browser tab).

## What staff do (dashboard)
- **Application form** (admin/owner edit, staff can look): title, introduction, consent text,
  retention days (30 to 365), steps and questions, document checklist, and the switch
  **Open for applications**. A starter form for your kind of institution is shown until you press
  *Save form*. The form stays closed until you tick the switch. The boxes on this page are the *questions* visitors will see, never place to type an applicant's answers. If the form gets messy, **Reset to starter form** (admins) brings the starter back; submitted applications are not changed.
- **Applications** (all staff): list with status counts and search, the applicant's answers exactly
  as they saw the questions, the ticked documents, a review status (New, In review, Needs info,
  Done) and a private note. Admins can delete one application or download a CSV.
- Staff never see unfinished drafts, only a count.

Field types: short text, long text, email, phone, number, date, choice (dropdown), tick box.
Mark one field each as the applicant's name, email and phone: the list and the CSV use them.
Limits: 8 steps, 15 questions per step (40 in total), 30 documents.

## Privacy design (and its limits)
| Rule | How |
|---|---|
| Consent first | The draft is created by accepting the consent text; the accepted wording and its version are stored with the application. Changing the wording makes new applicants accept it again. |
| Retention | Submitted applications: `retention_days` (default 90) after submitting. Drafts: `APPLICATION_DRAFT_DAYS` (default 14) after the last save. The applicant is told both numbers. A shorter setting also applies to applications already received; a longer one never extends what an applicant was promised. |
| Automatic deletion | The app runs a purge every `PURGE_INTERVAL_MINUTES` (60), the worker does too, and you can run `python -m scripts.purge_applications`. Expired data is also refused by the API before the purge runs. |
| No personal data in logs | Handlers log counts and reference codes only; a test fails if an answer reaches a log line. |
| Own link per applicant | A signed token for one application of one institution; it cannot be confused with a chat token. |
| Abuse limits | Per-IP limit on new drafts per hour, per-application save limit, a cap on open drafts per institution, size limits on answers, institution origin allow-list. |
| CSV | Admin/owner only, UTF-8 with BOM (Excel shows Tamil/Hindi), cells starting with `= @ + -` are neutralised against spreadsheet formula injection. |

Limits you should know about: answers are stored in the database as readable JSON (no field-level
encryption), so protect the database and its backups; the document checklist is self-declared;
this is good practice and keeps a consent record, but it is not legal advice. Check what India's
DPDP Act (or your local law) requires of your institution before using it with real applicants.
Do not ask for more personal or medical information than the admissions desk needs.

## Try it (Docker)
```powershell
docker compose up -d --build            # applies migration 0003 on start
# Dashboard -> Application form -> tick "Open for applications" -> Save form
# Open http://localhost:8000/chat?key=<site key>  -> "Apply now"
docker compose exec app python -m scripts.purge_applications
```

## API summary
Visitor (`/api/v1/public/{site_key}/apply/...`, header `X-Application-Token`):
`GET /form`, `POST /start`, `GET|PUT|DELETE /application`, `POST /application/submit`.
Staff (`/api/v1/admin/{slug}/applications/...`): `GET|PUT /form`, `GET ""`, `GET /{id}`,
`PATCH /{id}`, `DELETE /{id}`, `GET /export.csv`. Interactive docs: `/docs` (dev mode).
