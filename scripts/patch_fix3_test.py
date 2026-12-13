"""One-off (Phase 6 fix 3): change ONE question in tests/test_tool_router.py.

The old test asked the model about "Am I eligible with 60% in 12th?". Fix 3 answers eligibility
questions with "no tool" WITHOUT asking the model (same result, 2 s faster), so the test needs a
question the rules cannot place. Safe to run twice; delete this file afterwards.
"""

import sys
from pathlib import Path

PATH = Path("tests/test_tool_router.py")
OLD = 'route_question("Am I eligible with 60% in 12th?", Scripted(says(None)))'
NEW = 'route_question("Tell me about campus placements", Scripted(says(None)))'

text = PATH.read_text(encoding="utf-8")
if NEW in text and OLD not in text:
    print("already patched")
elif text.count(OLD) == 1:
    PATH.write_text(text.replace(OLD, NEW), encoding="utf-8", newline="\n")
    print("patched 1 line in", PATH)
else:
    print("NOT patched: expected line not found exactly once. Send me that test.", file=sys.stderr)
    sys.exit(1)
