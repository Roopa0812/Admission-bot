# Phase 10: analytics page

Staff page **Analytics** in the dashboard (menu, any staff role), backed by
`GET /api/v1/admin/<tenant>/analytics?days=30` (`days` 1-365; the page offers 7, 30 and 90).

What it returns, for one tenant only:

- `total_questions`: questions in the period that have a saved answer.
- `by_topic`: fees, scholarships, hostel, how to apply, eligibility, dates, placements,
  programmes, other. Found by keyword rules on the question (English and Hindi), no model.
  The first matching topic wins ("hostel fee" is hostel, "application fee" is fees), so topics
  are a good guide, not exact. Rules live in `app/services/topics.py`.
- `by_source`: `database` (the answer cites "Admission database"), `documents` (cites
  something else), `not_answered` (cites nothing: the bot declined or handed over).
- `unanswered_by_reason`: why, read from the chat's escalation log (`no_relevant_context`,
  `model_declined`, `llm_error`, `user_requested_human`, or `unknown` when it was not recorded,
  for example when one chat logged more than 20 escalations).

Limits: only chats still stored are counted (purged old chats are gone); no new table or
migration; at most 40,000 messages are read per request (`truncated` says when that was hit).
