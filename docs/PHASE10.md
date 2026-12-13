# Phase 10, step 1: Hindi, citation repair, "talk to someone"

## Language (app/services/language.py)
The answer language is chosen by SCRIPT, never by a model.
- Mostly Devanagari letters -> Hindi ("hi").
- Everything else -> English ("en"), the default. Tamil questions and Hindi written in English
  letters ("fees kitni hai") are answered in English.

## Hindi answers
- Fee, seat, date and hostel answers from the admission database use fixed Hindi templates
  (app/tools/format_hi.py). The model never writes a number or a date: every digit is copied from
  the stored row, and a test checks that the Hindi and English answers contain the same numbers.
- Programme names, hostel "includes" text and date labels stay as stored (English).
- Answers from documents: the model is told to reply in Hindi when the question is Hindi, and in
  English otherwise. Amounts and dates are copied from the passages, but they are NOT template
  text, so the exactness guarantee above applies to database answers only.
- Language line: the last line of every prompt names the answer language ("English only" or Hindi),
  because a small model follows the end of a prompt better than a rule in the middle. Tamil and
  Hinglish questions are told to answer in English.
- "I couldn't find that": there is a Hindi version (with the escalation email when one is set).

## Citation repair (app/services/answering.py)
- No [n] mark: the passage sharing the most terms with the answer is cited (passage 1 if none).
- A mark that points at a weak passage while another passage matches far better (at least 3 shared
  terms and at least twice as many as any cited passage): that passage is shown and the marks in
  the text are renumbered. Tunable: SWITCH_MIN_TERMS, SWITCH_FACTOR.

## "I want to talk to someone" (app/services/shortcuts.py)
Short messages (200 characters or less) such as "I want to talk to someone", "speak to a human",
"मुझे किसी से बात करनी है" get a fixed reply and the existing "Talk to a person" button
(escalate=true). No search and no model call, and it does not wait for a generation slot. The turn
is saved as an escalation with reason `user_requested_human`; the contact form still posts to
/escalate as before.

## Not done in this step
The button label and the chat page text stay English. The tool catalog's programme list is still the
demo list. Analytics page: next step.
