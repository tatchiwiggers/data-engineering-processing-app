# Stationeers on Steam: an end-to-end data pipeline

[![CI](https://github.com/tatchiwiggers/data-engineering-processing-app/actions/workflows/ci.yml/badge.svg)](https://github.com/tatchiwiggers/data-engineering-processing-app/actions/workflows/ci.yml)

**Airflow 3 · dbt-core · Snowflake · Streamlit · Docker**

This project collects public data about the game [Stationeers](https://store.steampowered.com/app/544550/Stationeers/) from Steam. It stores the data in a Snowflake warehouse, models it with dbt and presents the findings in a Streamlit dashboard. It works like a small analytics stack at a company: scheduled ingestion, an append-only raw layer, tested transformations, separate dev and prod environments, and a front end that reads the modelled tables live.

It answers three questions about the game:

1. **How has the game's reception changed** over its 9+ years on Steam?
2. **Do updates matter?** Do months with a patch bring more reviews, or better ones?
3. **How far do players get?** Where do players stop progressing, judging by achievement unlock rates?

It also collects data that Steam does not keep: an **hourly history of concurrent players**. Over time this shows how player numbers move before and after each patch.

---

## Table of contents

- [Architecture](#architecture)
- [What happens, step by step](#what-happens-step-by-step)
- [Data sources](#data-sources)
- [Ingestion (Airflow)](#ingestion-airflow)
- [Raw layer (Snowflake)](#raw-layer-snowflake)
- [Transformations (dbt)](#transformations-dbt)
- [Data quality](#data-quality)
- [The findings app (Streamlit)](#the-findings-app-streamlit)
- [Design decisions](#design-decisions)
- [Repository layout](#repository-layout)
- [Running it yourself](#running-it-yourself)
- [Deploying the dashboard to Streamlit Community Cloud](#deploying-the-dashboard-to-streamlit-community-cloud)
- [Tests](#tests)
- [Known limitations](#known-limitations)

---

## Architecture

```mermaid
flowchart LR
    subgraph Steam["Steam public APIs"]
        A1[Player count]
        A2[Store details]
        A3[News / patch notes]
        A4[Achievement %]
        A5[Review histogram]
    end

    subgraph Airflow["Airflow 3 (Docker)"]
        D1["stationeers_player_count_hourly<br/>@hourly"]
        D2["stationeers_steam_daily<br/>06:00 UTC"]
        D3["stationeers_dbt_build<br/>triggered by Asset"]
    end

    subgraph Snowflake
        RAW[("RAW.STEAM_API_RESPONSES<br/>append-only JSON")]
        STG["STAGING<br/>views"]
        MARTS["MARTS<br/>tables"]
    end

    A1 --> D1
    A2 & A3 & A4 & A5 --> D2
    D1 --> RAW
    D2 --> RAW
    D2 -. Asset event .-> D3
    D3 -->|dbt build| STG --> MARTS
    MARTS --> ST["Streamlit dashboard"]
```

| Layer | Technology | Role |
|---|---|---|
| Orchestration | Apache Airflow 3.4 (LocalExecutor, Postgres metadata DB) | Schedules API calls, retries failures, starts dbt when new data lands |
| Storage | Snowflake (XS warehouse, auto-suspend 60 s) | Raw JSON landing table plus modelled schemas |
| Transformation | dbt-core + dbt-snowflake | Parses JSON, deduplicates, builds facts and dimensions, runs data tests |
| Presentation | Streamlit + Altair | Interactive dashboard whose text is generated from the data |
| Packaging | Docker Compose | One command starts the whole stack locally |

---

## What happens, step by step

1. **Every hour**, Airflow asks Steam how many people are playing Stationeers and stores the response.
2. **Every day at 06:00 UTC**, Airflow fetches the store page (price, discount, review count), the latest 100 news posts, global achievement unlock rates and the full monthly review history. The four calls run in parallel as mapped tasks.
3. Each response is written **unchanged** as one JSON row in Snowflake (`RAW.STEAM_API_RESPONSES`).
4. When all four daily loads succeed, the DAG emits an **Airflow Asset event**. That event starts the dbt DAG, so no time-based guessing is needed.
5. dbt first checks **source freshness**, then runs `dbt build`: staging views parse the JSON, mart tables are rebuilt, and every data test must pass.
6. The **Streamlit app** queries the marts live and renders charts with plain-language findings. The sentences are templates filled with values computed at page load.

---

## Data sources

All five endpoints are public and need no API key. Stationeers' Steam app id is `544550`.

| Endpoint name | Steam URL | Cadence | What it gives |
|---|---|---|---|
| `player_count` | `ISteamUserStats/GetNumberOfCurrentPlayers/v1` | hourly | Players online right now |
| `app_details` | `store.steampowered.com/api/appdetails` | daily | Price, discount, total recommendations, DLC count, achievement count |
| `news` | `ISteamNews/GetNewsForApp/v2` | daily | Latest 100 news posts with full text and tags (incl. `patchnotes`) |
| `achievement_percentages` | `ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2` | daily | % of owners who have unlocked each achievement |
| `review_histogram` | `store.steampowered.com/appreviewhistogram/{app_id}` | daily | Monthly thumbs-up / thumbs-down counts **since launch** |

The review histogram is the data behind the review graph on the Steam store page. Its first call returns the game's full review history, so the dashboard has years of data on day one. Steam does not provide historical player counts, so that history only exists because this pipeline collects it.

---

## Ingestion (Airflow)

Code: [airflow/dags/](airflow/dags/)

### DAGs

| DAG | Schedule | Tasks |
|---|---|---|
| `stationeers_player_count_hourly` | `@hourly` | `ingest(player_count)` |
| `stationeers_steam_daily` | `0 6 * * *` | `ingest` mapped over 4 endpoints → `mark_daily_snapshot_loaded` (emits Asset) |
| `stationeers_dbt_build` | on Asset `stationeers_steam_daily_raw` | `dbt source freshness` → `dbt build --target prod` |

Both ingestion DAGs use a single task factory, `make_ingest_task`, which fetches the data and loads it into Snowflake.

### The Steam client ([common/steam.py](airflow/dags/common/steam.py))

The client is small, but it is built to handle the ways Steam fails in practice:

- **Declarative endpoint registry.** Each endpoint is an `Endpoint` dataclass with its URL, query parameters and an `is_valid` check on the response shape. Adding a source means adding one entry.
- **Retries at two levels.** A `requests` session retries 429 and 5xx responses with exponential backoff and honours `Retry-After`. Airflow adds 3 task-level retries, also with exponential backoff.
- **Redirects are treated as failures.** Steam's store sometimes redirects blocked clients to its home page instead of returning an error. Redirects are disabled and raise an error, so an HTML page is never parsed as data.
- **Payload validation.** Steam sometimes returns `player_count: 0` with `result: 1` for a game people are playing. The validator rejects that response, so the task retries instead of storing a false zero.
- **Pinned locale.** Store calls pin `cc=us` and `l=english`, so prices and text can be compared across days.

### Loading ([common/snowflake_raw.py](airflow/dags/common/snowflake_raw.py))

Each API call becomes one row in the landing table, which the loader creates on its first run. It uses `INSERT … SELECT PARSE_JSON(...)` because Snowflake does not allow `PARSE_JSON` inside `VALUES`. The module does not import Airflow, so it can be unit-tested without it.

### Why one DAG emits a single Asset event

If the Asset were declared as an outlet on the mapped `ingest` task, it would fire once per endpoint, and dbt would run four times a day. A separate `mark_daily_snapshot_loaded` task runs after all mapped tasks succeed and emits **one** event, so dbt runs once per daily snapshot.

---

## Raw layer (Snowflake)

```sql
RAW.STEAM_API_RESPONSES (
    endpoint     STRING,        -- which API
    app_id       NUMBER,
    request_url  STRING,
    payload      VARIANT,       -- untouched JSON body
    fetched_at   TIMESTAMP_TZ,  -- when the API was called (UTC)
    dag_run_id   STRING,        -- lineage back to the Airflow run
    loaded_at    TIMESTAMP_TZ DEFAULT CURRENT_TIMESTAMP()
)
```

The table is **append-only** and stores the **unparsed** response. If a parsing bug is found, or a new field becomes useful, every model can be rebuilt from the stored history without calling Steam again. Each row records the Airflow run that loaded it.

The Snowflake objects are created once by [snowflake/setup.sql](snowflake/setup.sql):

- a dedicated **`STATIONEERS_PIPELINE` role** that owns the database (so dbt can create schemas)
- an **XS warehouse** that suspends after 60 s idle, which keeps costs low
- a **`STATIONEERS_SVC` service user** that signs in with a **key pair only**, with no password

---

## Transformations (dbt)

Code: [dbt/](dbt/)

```
RAW.STEAM_API_RESPONSES
 ├── stg_steam__player_counts ──────► fct_daily_players ──┐
 ├── stg_steam__store_snapshots ────► fct_daily_store     │
 ├── stg_steam__news ───────────────┬─────────────────────┴► fct_patch_impact
 │                                  └► fct_monthly_reviews
 ├── stg_steam__review_months ──────► fct_monthly_reviews
 └── stg_steam__achievement_percentages ► dim_achievements
```

### Staging (views, schema `STAGING`)

Each staging model reads one endpoint from the raw table, parses the JSON with Snowflake's `VARIANT` paths and `LATERAL FLATTEN`, and deduplicates:

| Model | Grain | Notable logic |
|---|---|---|
| `stg_steam__player_counts` | app × hour | Drops invalid / zero responses; keeps the latest sample if retries land twice in an hour |
| `stg_steam__store_snapshots` | app × day | Unwraps the app-id-keyed payload; converts prices from cents; parses `release_date` |
| `stg_steam__news` | news post | Each day re-fetches the latest 100 posts, so this deduplicates on post id; flags `is_patch_notes` from tags |
| `stg_steam__review_months` | app × month | Each day re-fetches the full history; keeps the newest version of each month (the current month keeps growing) |
| `stg_steam__achievement_percentages` | achievement × day | Casts Steam's string percentages (`"26.7"`) to floats |

Surrogate keys use `dbt.hash(dbt.concat(...))`, and deduplication uses Snowflake's `QUALIFY row_number() … = 1`.

### Marts (tables, schema `MARTS`)

| Model | Question it answers | Key columns |
|---|---|---|
| `fct_monthly_reviews` | How have review volume and sentiment changed, and do patch months differ? | `pct_positive`, `pct_positive_3m` (rolling 3-month), `patches_released`, `has_patch_history`, `is_partial_month` |
| `fct_daily_players` | How many people play each day? | `avg_players`, `peak_players`, `avg_players_7d_rolling`, `is_complete_day` (≥ 20 of 24 hours sampled) |
| `fct_patch_impact` | Did player counts change in the week after a patch? | `avg_players_7d_before/after`, `players_change_pct`, `is_comparable` (≥ 5 days of data on each side) |
| `fct_daily_store` | What did the store page show each day? | `sale_price`, `discount_pct`, `is_on_sale`, `new_recommendations` (day-over-day) |
| `dim_achievements` | How rare is each achievement? | `unlock_pct`, `rarity_tier` (ultra rare / rare / uncommon / common), `rarity_rank`, change since first seen |

Several columns record how much the data can support, so a chart does not overstate a result:

- `has_patch_history` is true only for months covered by the news data. The news API returns only the latest 100 posts, so for older months a patch count of 0 means "unknown", not "no patches".
- `is_partial_month` marks the current month, which is not finished yet.
- `is_complete_day` and `is_comparable` stop partial days, such as the first day of collection or an outage, from distorting the patch comparisons.

### Environments

A custom [`generate_schema_name`](dbt/macros/generate_schema_name.sql) macro separates the environments:

- **prod** (run by Airflow) writes to `STAGING` and `MARTS`
- **dev** (run by hand with `docker compose run --rm dbt build`) writes to `DEV_STAGING` and `DEV_MARTS`

Running dbt by hand can therefore never overwrite the tables the dashboard reads.

dbt runs in its **own virtualenv** inside the Airflow image (`/opt/dbt-venv`), so dbt's dependencies cannot conflict with Airflow's.

---

## Data quality

dbt checks quality on every run. If a test fails, the build fails and Airflow shows the run as failed.

- **Source freshness.** `RAW.STEAM_API_RESPONSES` warns after 3 hours without new data and errors after 26 hours. This catches a stalled hourly DAG.
- **Generic tests.** `unique` / `not_null` on every surrogate key, `accepted_values` on `endpoint` and `rarity_tier`, and a `relationships` test from `fct_patch_impact` to `stg_steam__news`.
- **Custom singular test** ([assert_valid_steam_metrics.sql](dbt/tests/assert_valid_steam_metrics.sql)). Fails if any value is impossible: negative player or review counts, unlock percentages or discounts outside 0–100.
- **Ingestion-time validation.** Bad responses are rejected in Python before they reach the warehouse (see above).

---

## The findings app (Streamlit)

Code: [streamlit/app.py](streamlit/app.py) · runs at `http://localhost:8501`, or on Streamlit Community Cloud (see [Deploying the dashboard](#deploying-the-dashboard-to-streamlit-community-cloud))

The dashboard queries the dbt marts live, with the session pinned to UTC, and caches results for 10 minutes. The header shows lifetime reviews, % positive, players online now, the current price (and discount, if on sale) and the number of achievements. There are five tabs:

| Tab | What it shows |
|---|---|
| 📈 **Reviews over time** | Monthly review volume since launch, positive above the line and negative below, with the three biggest months labelled with their headline update. Then **% positive by year with 95% confidence intervals** (Wilson score) against the lifetime average, which shows which years really differ and which only look different because they had few reviews. |
| 🛠️ **Do updates matter?** | One dot per month, patch vs no patch, with medians on a log scale; % positive per group with confidence intervals. A **permutation test** (20,000 reshuffles of which months count as "patch months") gives each comparison a p-value. Also: update cadence, and player counts 7 days before vs after each patch once enough hourly data exists. |
| 🏆 **Player progression** | Headline numbers, the drop-off curve of every achievement from most to least common with rarity-tier lines, and **funnel bars** for two achievement chains (e.g. Furnace Apprentice → Journeyman → Master). |
| 👥 **Live players** | The hourly concurrent-player series this pipeline collects. |
| ⚙️ **Pipeline** | How the data flows, plus a freshness table (last load time and call count per endpoint) read from the raw table. |

**The text below each chart is computed from the data**, including its verdict. For example, whether a gap is called "good evidence" or "no clear evidence" depends on the p-value at page load, so the text stays correct as the data changes. Each finding also states its limits: correlation is not causation, December spikes overlap the Steam Winter Sale, and Steam's unlock rates count every owner, including people who barely played.

**Design.** Dark theme, set in [.streamlit/config.toml](.streamlit/config.toml). The chart colors are the dark-mode steps of a reference palette, checked with a colorblind-safety and contrast validator against the `#191919` background. Every chart has a "Show the data" table, so no value depends on color alone.

---|---|
| 📈 **Reviews over time** | A mirrored bar chart of positive vs negative reviews each month since launch. The three biggest months are labelled with that month's headline update, read from the news data. A second chart shows monthly % positive with a 3-month rolling line and the lifetime average. |
| 🛠️ **Do updates matter?** | Compares months with a patch against months without one: average and median review volume, and share of positive reviews. Also shows a chart of how often patches and other news are posted, the median days between patches, and a table of player counts 7 days before vs after each patch once enough hourly data exists. |
| 🏆 **Player progression** | Achievements ranked from most to least common, as a drop-off curve with a 5% "ultra rare" line. It shows how many buyers never unlock even the easiest achievement, which suggests where in the game players stop. |
| 👥 **Live players** | The hourly concurrent-player series this pipeline collects. |
| ⚙️ **Pipeline** | How the data flows, plus a freshness table (last load time and call count per endpoint) read from the raw table. |

**The text below each chart is computed from the data.** For example, "Months in which a patch shipped drew X% more reviews on average", or "about Y% of buyers never reach even the easiest milestone" are filled in from the marts when the page loads, so the text stays correct as the data changes. Each finding also states its limits: correlation is not causation, December spikes overlap the Steam Winter Sale, and Steam's unlock rates count every owner, including people who barely played.

---

## Design decisions

| Decision | Why |
|---|---|
| **ELT, not ETL.** Raw JSON lands as-is and all parsing happens in dbt | Raw data can be replayed, every transformation is SQL with version control and tests, and a parsing bug never loses data |
| **Asset-driven (data-aware) scheduling** for dbt | dbt runs when new data exists rather than at a fixed time that may come before the load has finished |
| **One combined Asset event** for the four daily loads | Avoids four dbt runs a day |
| **Key-pair auth, service user, least-privilege role** | No passwords in config; Snowflake is retiring password-only sign-in; the pipeline cannot touch other databases |
| **Columns that record data coverage** (`has_patch_history`, `is_comparable`, `is_complete_day`, `is_partial_month`) | Charts can filter out data that cannot support a conclusion, and say so |
| **Dev/prod schema separation** in a dbt macro | Experimenting by hand is safe |
| **dbt in its own venv** inside the Airflow image | Avoids dependency conflicts between Airflow and dbt |
| **`catchup=False`** on the hourly DAG | The player-count API returns only the current value, so backfilling past hours is not possible |
| **XS warehouse, 60 s auto-suspend** | The workload is a few KB per hour; compute is billed only while queries run |
| **Pure-Python ingestion modules** (no Airflow imports in `common/`) | The client and loader can be unit-tested quickly without an Airflow install |

---

## Repository layout

```
.
├── airflow/
│   └── dags/
│       ├── stationeers_steam_ingest.py   # hourly + daily ingestion DAGs
│       ├── stationeers_dbt.py            # Asset-triggered dbt DAG
│       └── common/
│           ├── steam.py                  # Steam API client + endpoint registry
│           ├── snowflake_raw.py          # raw landing table + loader
│           └── assets.py                 # shared Airflow Assets
├── dbt/
│   ├── models/staging/steam/             # stg_steam__* views + sources/tests
│   ├── models/marts/                     # fct_* / dim_* tables + tests
│   ├── macros/generate_schema_name.sql   # dev/prod schema routing
│   ├── tests/assert_valid_steam_metrics.sql
│   └── profiles.yml                      # env-var driven, no secrets
├── streamlit/app.py                      # findings dashboard
├── snowflake/setup.sql                   # one-time role/warehouse/db/user setup
├── snowflake/dashboard_setup.sql         # read-only user + capped warehouse for the dashboard
├── .streamlit/config.toml                # dashboard theme (Docker and Streamlit Cloud)
├── docker/                               # Airflow (+dbt) and Streamlit images
├── docker-compose.yaml                   # whole stack
├── tests/test_steam.py                   # unit tests for client + loader
├── .github/workflows/ci.yml              # CI: tests, dbt parse, image build + DAG import
├── secrets/                              # Snowflake private key (git-ignored)
├── pyproject.toml                        # local test environment + pytest config
└── .env.example
```

---

## Running it yourself

**You need:** Docker with Compose, OpenSSL, and a Snowflake account (the free trial is enough).

### 1. Create a Snowflake key pair

The pipeline signs in as a service user with key-pair auth, so it needs no password.

```bash
openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out secrets/snowflake_key.p8 -nocrypt
openssl rsa -in secrets/snowflake_key.p8 -pubout -out secrets/snowflake_key.pub
chmod 644 secrets/snowflake_key.p8   # the Airflow container must be able to read it
```

`secrets/` is git-ignored except for `.gitkeep`.

### 2. Create the Snowflake objects

Open [snowflake/setup.sql](snowflake/setup.sql) and replace `PASTE_PUBLIC_KEY_BODY_HERE` with the body of `secrets/snowflake_key.pub`, on one line, without the `BEGIN`/`END` lines:

```bash
grep -v -- '-----' secrets/snowflake_key.pub | tr -d '\n'
```

Run the script as `ACCOUNTADMIN` in a Snowsight worksheet. It creates the `STATIONEERS_PIPELINE` role, the `STATIONEERS_WH` warehouse, the `STATIONEERS` database with a `RAW` schema, and the `STATIONEERS_SVC` user. It is safe to re-run. If the user already exists and you change the key:

```sql
ALTER USER STATIONEERS_SVC SET RSA_PUBLIC_KEY = '...';
```

### 3. Configure the environment

```bash
cp .env.example .env
# set SNOWFLAKE_ACCOUNT (orgname-accountname) and AIRFLOW_UID=$(id -u)
```

### 4. Start the stack

```bash
docker compose run --rm dbt debug          # check the Snowflake connection
docker compose up -d --build               # Airflow UI: http://localhost:8080 (airflow / airflow)
docker compose up -d --build streamlit     # dashboard:  http://localhost:8501
```

In the Airflow UI, **unpause all three DAGs**. They start paused. You can trigger `stationeers_steam_daily` by hand to fill the warehouse right away. When it finishes, `stationeers_dbt_build` runs on its own, and the dashboard has years of review history plus the current achievements and news.

To run dbt by hand against the dev schemas:

```bash
docker compose run --rm dbt build
```

> Running on a remote VM? Forward ports 8080 and 8501 (e.g. with VS Code port forwarding) to open the UIs locally.

---

## Deploying the dashboard to Streamlit Community Cloud

The dashboard can be hosted for free on [Streamlit Community Cloud](https://share.streamlit.io), with a public `*.streamlit.app` link. There it signs in as a **separate, read-only Snowflake user**, never as the pipeline's user, because the pipeline's role owns the whole database.

### 1. Create the read-only user and its warehouse

Generate a key pair for the dashboard:

```bash
openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out secrets/dashboard_key.p8 -nocrypt
openssl rsa -in secrets/dashboard_key.p8 -pubout -out secrets/dashboard_key.pub
```

Paste the public key body into [snowflake/dashboard_setup.sql](snowflake/dashboard_setup.sql) (same steps as for `setup.sql`) and run it as `ACCOUNTADMIN` in Snowsight. It creates:

- the `STATIONEERS_DASHBOARD` role, with `SELECT` on the marts, the staging views and the raw table, and nothing else. It uses future grants, because dbt re-creates its tables and views on every run.
- the `STATIONEERS_DASHBOARD_WH` warehouse (XS, suspends after 60 s), with a **resource monitor that caps it at 5 credits a month** and suspends it at the cap. Website traffic can't run up the bill or slow down the pipeline.
- the `STATIONEERS_DASHBOARD` service user, key-pair sign-in only.

### 2. Deploy

1. On [share.streamlit.io](https://share.streamlit.io), sign in with GitHub and click **Create app → Deploy a public app from GitHub**.
2. Pick this repository, branch `master`, main file path `streamlit/app.py`. Under **Advanced settings**, choose Python 3.12.
3. In **Secrets**, paste:

```toml
SNOWFLAKE_ACCOUNT = "orgname-accountname"
SNOWFLAKE_USER = "STATIONEERS_DASHBOARD"
SNOWFLAKE_ROLE = "STATIONEERS_DASHBOARD"
SNOWFLAKE_WAREHOUSE = "STATIONEERS_DASHBOARD_WH"
SNOWFLAKE_DATABASE = "STATIONEERS"
SNOWFLAKE_PRIVATE_KEY = """
-----BEGIN PRIVATE KEY-----
...contents of secrets/dashboard_key.p8...
-----END PRIVATE KEY-----
"""
```

4. Click **Deploy**. Dependencies come from [streamlit/requirements.txt](streamlit/requirements.txt) and the theme from [.streamlit/config.toml](.streamlit/config.toml).

The app reads each setting from the environment first (Docker, `.env`) and then from Streamlit secrets. The key can be the PEM text itself (`SNOWFLAKE_PRIVATE_KEY`) or a file path (`SNOWFLAKE_PRIVATE_KEY_PATH`), so the same code runs in both places. The pipeline keeps running on Docker and refreshes the data the hosted dashboard reads.

---

## Tests

Unit tests cover the Steam client and the raw loader. They mock HTTP and Snowflake, so they need neither network access nor Airflow:

```bash
poetry install    # requests + pytest, for local testing only; the services run in Docker
poetry run pytest
```

`pyproject.toml` puts `airflow/dags` on the test path and skips the network tests by default.

They check that every endpoint accepts valid payloads and rejects malformed ones, that redirects, non-JSON bodies and HTTP errors raise errors, that a zero player count is rejected, that the review-histogram URL contains the app id, and that the loader creates the table before inserting a timezone-aware row.

A second set of tests calls the real Steam APIs:

```bash
poetry run pytest -m network
```

dbt's data tests run as part of `dbt build` (see [Data quality](#data-quality)).

### Continuous integration

[GitHub Actions](.github/workflows/ci.yml) runs three jobs in parallel on every push and pull request to `master`. None of them connects to Snowflake or Steam, so CI needs no secrets:

| Job | What it checks |
|---|---|
| **Unit tests** | Installs the Poetry environment and runs the pytest suite |
| **dbt parse** | Compiles every model, source, ref and test definition, so broken SQL/Jinja or a missing ref fails the build. It uses placeholder connection values and never connects to Snowflake. |
| **Docker images + DAG import** | Validates `docker-compose.yaml`, builds the Airflow and Streamlit images, and loads every DAG inside the real Airflow image. It fails on any import error, or if there aren't exactly 3 DAGs. |

---

## Known limitations

- **News history is capped at 100 posts.** Patch counts are only reliable from the month of the oldest post onward. The model flags this with `has_patch_history`, and the dashboard filters on it.
- **Player-count history starts when the pipeline was first run.** Steam has no historical endpoint, so `fct_patch_impact` fills in only as patches are released while the pipeline runs.
- **The review-histogram endpoint is not documented.** It has been stable and backs the Steam store page, but Steam could change it. Payload validation would then fail the task instead of loading bad data.
- **Correlation, not causation.** Patch months and review spikes line up, but big updates are often released near Steam sales, and the analysis cannot separate the two effects.
- **One game.** The app id is a constant, but the raw table, the staging models and every key already include `app_id`. Tracking more games would mostly mean looping the ingest task over several ids.
