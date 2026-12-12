-- One-time Snowflake setup for the Stationeers pipeline.
-- Run as ACCOUNTADMIN in a Snowsight worksheet. Safe to re-run.
--
-- Before running: generate a key pair (see README) and paste the PUBLIC key body
-- (without the BEGIN/END lines) into RSA_PUBLIC_KEY below.

USE ROLE ACCOUNTADMIN;

-- Role the pipeline (Airflow + dbt) runs as. Granted to SYSADMIN so admins can see its objects.
CREATE ROLE IF NOT EXISTS STATIONEERS_PIPELINE;
GRANT ROLE STATIONEERS_PIPELINE TO ROLE SYSADMIN;

-- Smallest warehouse, suspends after 60s idle: this workload is tiny.
-- WAREHOUSE_TYPE is explicit: some accounts create ADAPTIVE (per-query billed, no fixed size) otherwise.
CREATE WAREHOUSE IF NOT EXISTS STATIONEERS_WH
    WAREHOUSE_TYPE = STANDARD
    WAREHOUSE_SIZE = XSMALL
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE;
GRANT USAGE, OPERATE ON WAREHOUSE STATIONEERS_WH TO ROLE STATIONEERS_PIPELINE;

-- The pipeline role owns the database, so dbt can create STAGING / MARTS / DEV_* schemas.
CREATE DATABASE IF NOT EXISTS STATIONEERS;
GRANT OWNERSHIP ON DATABASE STATIONEERS TO ROLE STATIONEERS_PIPELINE COPY CURRENT GRANTS;

USE ROLE STATIONEERS_PIPELINE;
-- The landing table itself is created by the ingestion DAG on its first run.
CREATE SCHEMA IF NOT EXISTS STATIONEERS.RAW;

USE ROLE ACCOUNTADMIN;

-- Service user: key-pair auth only (Snowflake is retiring password-only sign-in).
CREATE USER IF NOT EXISTS STATIONEERS_SVC
    TYPE = SERVICE
    DEFAULT_ROLE = STATIONEERS_PIPELINE
    DEFAULT_WAREHOUSE = STATIONEERS_WH
    RSA_PUBLIC_KEY = 'PASTE_PUBLIC_KEY_BODY_HERE'
    COMMENT = 'Airflow + dbt for the Stationeers Steam pipeline';
GRANT ROLE STATIONEERS_PIPELINE TO USER STATIONEERS_SVC;

-- Optional: give your own user the role so you can query the marts.
-- GRANT ROLE STATIONEERS_PIPELINE TO USER <your_user>;
