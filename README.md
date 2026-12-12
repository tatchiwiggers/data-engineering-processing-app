# Stationeers Steam pipeline

Airflow pulls Stationeers data from the Steam APIs into Snowflake (`STATIONEERS.RAW`), then dbt builds staging and mart models on top.

- `airflow/dags/`: `stationeers_player_count_hourly` and `stationeers_steam_daily` (Steam → RAW; daily = store, news, achievements, review history), and `stationeers_dbt_build` (dbt build)
- `dbt/`: staging models (`stg_steam__*`) and marts (`fct_monthly_reviews`, `fct_daily_players`, `fct_daily_store`, `fct_patch_impact`, `dim_achievements`)
- `snowflake/setup.sql`: one-time Snowflake setup

## 1. Snowflake key pair

The pipeline signs in as a service user with key-pair auth, so it needs no password.

```bash
openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out secrets/snowflake_key.p8 -nocrypt
openssl rsa -in secrets/snowflake_key.p8 -pubout -out secrets/snowflake_key.pub
chmod 644 secrets/snowflake_key.p8   # the Airflow container must be able to read it
```

`secrets/` is git-ignored except for `.gitkeep`.

## 2. Snowflake objects

Open `snowflake/setup.sql` and replace `PASTE_PUBLIC_KEY_BODY_HERE` with the body of `secrets/snowflake_key.pub`. Leave out the `BEGIN`/`END` lines and join it onto one line:

```bash
grep -v -- '-----' secrets/snowflake_key.pub | tr -d '\n'
```

Then run the script as `ACCOUNTADMIN` in a Snowsight worksheet. It creates:

- the `STATIONEERS_PIPELINE` role
- the `STATIONEERS_WH` warehouse (XS, auto-suspend 60s)
- the `STATIONEERS` database with a `RAW` schema
- the `STATIONEERS_SVC` user

The script is safe to re-run. If the user already exists and you change the key, run:

```sql
ALTER USER STATIONEERS_SVC SET RSA_PUBLIC_KEY = '...';
```

## 3. Environment

```bash
cp .env.example .env   # then set SNOWFLAKE_ACCOUNT (orgname-accountname) and AIRFLOW_UID=$(id -u)
```

## 4. Run

```bash
docker compose run --rm dbt debug    # checks the Snowflake connection
docker compose up -d --build         # Airflow UI: http://localhost:8080 (airflow / airflow)
docker compose run --rm dbt build    # dbt by hand, into DEV_* schemas
```

In the UI, unpause all three DAGs. `stationeers_dbt_build` runs whenever `stationeers_steam_daily` updates the RAW data.

## Findings app (Streamlit)

```bash
docker compose up -d --build streamlit   # http://localhost:8501
```

`streamlit/app.py` reads the marts live (as `STATIONEERS_SVC`, in UTC). Tabs: reviews over time (9 years of monthly review history), whether updates matter (review activity and sentiment in patch vs non-patch months), player progression (achievement drop-off curve), live players, and pipeline freshness. Every insight sentence is computed from the data. On a remote VM, forward ports 8501, 8080 and 8081 to open them locally.

## Tests

```bash
pytest tests/
```
