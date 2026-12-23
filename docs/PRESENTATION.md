# Presenting the project

Run `reset-demo.bat` shortly before class, then `start.bat`. Do one full practice run on the same laptop.

## Demo, about 7 minutes

1. **Problem.** Food is left over in one place while people need it nearby. Finding a match by phone is slow.
2. **Donate.** Keep the demo sentence and click *Read my description*. Show the category, quantity, time and
   the reason for "vegetarian". After 7 PM the system correctly suggests tomorrow.
3. **Confirm.** Tick the allergen box and publish. Hope Shelter should be first.
4. **Why the others do not fit.** One request needs halal, one needs vegan, one is too far away.
5. **MongoDB document.** Open it at the bottom of the page and point out the free-form metadata.
6. **Reserve.** Show the pickup code, then cancel it to show the stock return.
7. **Database lab.** Run the race without a lock, then with one. Then run the index comparison.

## Questions you may be asked

**Why two databases?** Stock and reservations need strict rules and transactions, which suits PostgreSQL.
Food descriptions vary from item to item, which suits documents.

**What if one database fails halfway?** The MongoDB document is written first as a draft. If PostgreSQL
rejects the donation, the draft is deleted. Later changes travel through the outbox table, which commits
together with the stock change and is retried.

**How do you stop overselling?** `SELECT ... FOR UPDATE` locks the donation row, the rules are checked again,
and only then is stock reduced. A CHECK constraint and a deferred trigger protect the data even if the code is wrong.

**Can it deadlock?** Every function locks the donation first and then the request, so no circular wait can form.

**Which isolation level?** Read Committed, with explicit row locks. Serializable would also work, but callers
would need to retry failed transactions.

**What is relational division here?** "All required diets are present in the donation", written as
`NOT EXISTS (required EXCEPT offered)`.

**Why not PostGIS?** Only distances between points are needed. `earthdistance` comes with PostgreSQL and
supports GiST indexes. PostGIS would be the choice for areas or routes.

**Is it really AI?** Yes, a small one: TF-IDF features with logistic regression choose the category. Diets,
allergens, quantity and time use readable rules, because a wrong allergen guess must be easy to explain.

**What would you add next?** Login with roles, road distances, and retraining from the donor corrections
already stored in `ai_predictions`.
