# Screenshots to capture

Take these on your own machine (real data, real answers). In Windows press **Win + Shift + S**,
drag a rectangle, then paste into Paint (or just open the Snipping Tool) and save as PNG in this
folder with exactly these names. Browser window about 1280 pixels wide looks best.

| File | Where | What to show |
|---|---|---|
| `01-chat-answer.png` | http://localhost:8000/chat?key=... | the question "What is the hostel fee for a double sharing room?" with the answer and its **Sources** line |
| `02-chat-handoff.png` | same page | "What is the average placement package?" -> the polite "could not find" message with the **Talk to a person** button |
| `03-widget-on-site.png` | http://localhost:9000 (fake college site) | the chat bubble open on the college page |
| `04-dashboard-sources.png` | /dashboard/ > Sources | the document list with status "ready" |
| `05-dashboard-unanswered.png` | /dashboard/ > Unanswered | the placement question in the list |
| `06-dashboard-conversations.png` | /dashboard/ > Conversations | a transcript with source links |
| `07-dashboard-settings.png` | /dashboard/ > Settings | the embed snippet (hide nothing: the `pk_` key is public by design) |
| `08-dashboard-analytics.png` | /dashboard/ > Analytics | the 30-day view with topics, database vs documents and the reasons table |

Do **not** capture: `.env`, your `SECRET_KEY`, passwords, or the terminal while a password is shown.

When the files are in place, open `README.md`, find the line `<!-- (screenshots are hidden until the
images exist ...` and delete that line and the line `-->` that ends the block, so the table shows.
Commit the PNGs (they are small).
