-- Read-only Snowflake access for the public Streamlit dashboard (Streamlit Community Cloud).
-- Run as ACCOUNTADMIN in a Snowsight worksheet, after setup.sql. Safe to re-run.
--
-- The dashboard gets its own user, role and warehouse, separate from the pipeline:
--   * it can only SELECT the tables the dashboard reads, so a leaked dashboard key
--     cannot change or delete anything;
--   * its warehouse has a monthly credit cap, so website traffic cannot run up the bill
--     or compete with the pipeline.
--
-- Before running: generate a key pair (see README) and paste the PUBLIC key body
-- (without the BEGIN/END lines) into RSA_PUBLIC_KEY below.

USE ROLE ACCOUNTADMIN;

-- ---------------------------------------------------------------- warehouse + spending cap
CREATE WAREHOUSE IF NOT EXISTS STATIONEERS_DASHBOARD_WH
    WAREHOUSE_TYPE = STANDARD
    WAREHOUSE_SIZE = XSMALL
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE
    COMMENT = 'Queries from the public Streamlit dashboard';

-- 5 credits a month is far more than a portfolio dashboard needs: each burst of visits wakes
-- the XS warehouse (1 credit/hour) for a minute or two. Raise or lower CREDIT_QUOTA as you like.
CREATE RESOURCE MONITOR IF NOT EXISTS STATIONEERS_DASHBOARD_MONITOR
    WITH CREDIT_QUOTA = 5
    FREQUENCY = MONTHLY
    START_TIMESTAMP = IMMEDIATELY
    TRIGGERS
        ON 80 PERCENT DO NOTIFY
        ON 100 PERCENT DO SUSPEND;
ALTER WAREHOUSE STATIONEERS_DASHBOARD_WH SET RESOURCE_MONITOR = STATIONEERS_DASHBOARD_MONITOR;

-- ---------------------------------------------------------------- read-only role
CREATE ROLE IF NOT EXISTS STATIONEERS_DASHBOARD;
GRANT ROLE STATIONEERS_DASHBOARD TO ROLE SYSADMIN;
GRANT USAGE ON WAREHOUSE STATIONEERS_DASHBOARD_WH TO ROLE STATIONEERS_DASHBOARD;

GRANT USAGE ON DATABASE STATIONEERS TO ROLE STATIONEERS_DASHBOARD;
GRANT USAGE ON SCHEMA STATIONEERS.MARTS   TO ROLE STATIONEERS_DASHBOARD;
GRANT USAGE ON SCHEMA STATIONEERS.STAGING TO ROLE STATIONEERS_DASHBOARD;
GRANT USAGE ON SCHEMA STATIONEERS.RAW     TO ROLE STATIONEERS_DASHBOARD;

-- dbt rebuilds the marts (tables) and staging models (views) on every run, which drops grants
-- on the old objects, so grant on the current objects AND on future ones.
GRANT SELECT ON ALL TABLES    IN SCHEMA STATIONEERS.MARTS   TO ROLE STATIONEERS_DASHBOARD;
GRANT SELECT ON FUTURE TABLES IN SCHEMA STATIONEERS.MARTS   TO ROLE STATIONEERS_DASHBOARD;
GRANT SELECT ON ALL VIEWS     IN SCHEMA STATIONEERS.STAGING TO ROLE STATIONEERS_DASHBOARD;
GRANT SELECT ON FUTURE VIEWS  IN SCHEMA STATIONEERS.STAGING TO ROLE STATIONEERS_DASHBOARD;

-- Only the landing table, for the dashboard's data-freshness panel (it is never re-created).
GRANT SELECT ON TABLE STATIONEERS.RAW.STEAM_API_RESPONSES TO ROLE STATIONEERS_DASHBOARD;

-- ---------------------------------------------------------------- service user (key pair only)
CREATE USER IF NOT EXISTS STATIONEERS_DASHBOARD
    TYPE = SERVICE
    DEFAULT_ROLE = STATIONEERS_DASHBOARD
    DEFAULT_WAREHOUSE = STATIONEERS_DASHBOARD_WH
    RSA_PUBLIC_KEY = 'PASTE_PUBLIC_KEY_BODY_HERE'
    COMMENT = 'Read-only user for the public Streamlit dashboard';
GRANT ROLE STATIONEERS_DASHBOARD TO USER STATIONEERS_DASHBOARD;

-- If the user already exists and you generate a new key:
-- ALTER USER STATIONEERS_DASHBOARD SET RSA_PUBLIC_KEY = '...';
