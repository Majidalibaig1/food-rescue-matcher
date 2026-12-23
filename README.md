# Food Rescue Matcher

Matches surplus food with nearby organizations that can use it. A donor writes one sentence, such as
"20 fresh vegetable meals available before 7 PM". The system reads it, checks it against the rules of
every open request and lets an organization reserve the food without any risk of overselling.

Advanced Database Management Systems project using **PostgreSQL**, **MongoDB**, **Python (FastAPI)**
and **scikit-learn**. It is a simulation: all donors and organizations are fictional.

![Matches for the demo donation](docs/images/matches.jpg)

## What it demonstrates

| Topic | Where |
|---|---|
| Constraint-based matching, relational division | [04_matching_functions.sql](database/postgresql/04_matching_functions.sql) |
| Transaction-safe reservations, row locks, idempotency | [05_transaction_functions.sql](database/postgresql/05_transaction_functions.sql) |
| Audit, outbox and deferred constraint triggers | [06_triggers.sql](database/postgresql/06_triggers.sql) |
| GiST indexes on places and time ranges, partial indexes | [03_indexes.sql](database/postgresql/03_indexes.sql) |
| Document validation, geospatial, text and wildcard indexes | [food_items.schema.json](database/mongodb/food_items.schema.json) |
| `$geoNear`, `$text` and `$facet` aggregation, GridFS images | [services.py](app/services.py) |
| Text classification and explainable diet and allergen rules | [analyzer.py](app/ai/analyzer.py) |

![Concurrency demonstration](docs/images/lab.jpg)

## Run it

**Windows.** Install Python 3.12, put the project in a short path such as `C:\food-rescue-matcher`,
and run `start.bat`. The first run downloads the Python packages, portable PostgreSQL 16 (304 MB) and
the MongoDB 8 server (29 MB). Then it opens http://127.0.0.1:8000.

**Your own servers, or Linux and macOS.** Copy `.env.example` to `.env`, enter your PostgreSQL and
MongoDB addresses, then run:

```
pip install -r requirements.txt
python manage.py start
```

`reset-demo.bat` rebuilds both databases with fresh demo data. `start.bat test` runs the tests.

## How it works

```mermaid
flowchart LR
    Text[Donor's sentence] --> AI[Classifier and text rules]
    AI --> Check[Donor confirms]
    Check --> API[FastAPI]
    API --> PG[(PostgreSQL<br>stock, rules, reservations)]
    API --> MG[(MongoDB<br>descriptions, images, metadata)]
    PG -- outbox events --> MG
```

PostgreSQL is the source of truth for stock and status. MongoDB holds the flexible description of the
food. Each stock change writes an outbox event in the same transaction, and the application then
copies it to MongoDB. Version numbers make repeated or late events harmless.

A request must pass seven rules: category, unit, diet, allergens, distance, shared pickup time and stock.
Requests that pass are ranked. The rules score counts for 85% (distance 30, quantity used 30, urgency 25,
shared time 15) and text similarity for 15%.

## Data model

```mermaid
erDiagram
    donors ||--o{ donations : offers
    organizations ||--o{ requests : makes
    donations ||--o{ reservations : "is reserved in"
    requests ||--o{ reservations : receives
    food_categories ||--o{ donations : classifies
    donations ||--o{ donation_diets : has
    donations ||--o{ donation_allergens : contains
    requests ||--o{ request_categories : accepts
    requests ||--o{ request_required_diets : requires
    requests ||--o{ request_excluded_allergens : excludes
    donations ||--o{ outbox_events : emits
    donations ||--|| food_items_MongoDB : "described by"
```

## Tests

45 tests cover the text analysis, each matching rule, both databases staying in step, and parallel
reservations: 12 simultaneous buyers of 5 meals each compete for 20 meals, and exactly 4 succeed.

The classifier reaches 92% in 5-fold cross-validation on 230 short examples written for this project.
That is a small, tidy set, so expect lower accuracy on real messages.

## Limits

- There is no login. Anyone who can open the site can act as any donor or organization, so run it locally only.
- Diet and allergen suggestions come from keywords. A person must confirm them before food is served.
- Distances are straight lines, not travel routes.
