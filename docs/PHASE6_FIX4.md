# Phase 6, fix 4: follow-up detection and forgotten citations

## The bug
"How do I apply?" asked right after "How much is the single AC room?" cited the hostel file.
`followup_query()` treated every question with 2 or fewer content words as a follow-up and glued
the previous question onto the search ("How much is the single AC room? how do i apply"), so the
hostel passage ranked first and the model got distracted by the hostel turn. When the model then
forgot to write [n], the citation fell back to passage #1, the hostel file.

## The fix (app/services/answering.py)
- A short message is merged with the previous question only if it looks like a **fragment**:
  it starts with and / also / then / plus / for / what about / how about (or Hindi "और"), or it is
  nothing but a programme, quota or room name ("ECE?", "NRI?", "single").
  Standalone short questions ("how do i apply", "scholarship?", "hostel?") are searched alone.
- When the model writes no [n], the citation is the passage whose words overlap the answer most
  (the earliest on a tie, passage 1 if nothing overlaps) instead of always passage 1.

## Known limits
- A bare topic word after another question ("scholarship?") is treated as a new question: a wrong
  merge is worse than a plain search. Rephrase as "and for scholarships?" to continue.
- The cue words are English plus Hindi "और"; Tamil cues are not added yet.
- Database answers still do not use the chat history ("and for ECE?" goes to the documents).

Tests: tests/test_followup_and_citation.py
