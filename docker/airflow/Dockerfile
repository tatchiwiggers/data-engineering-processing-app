FROM apache/airflow:3.4.1

# dbt lives in its own virtualenv so its dependencies never fight with Airflow's.
USER root
COPY dbt/requirements.txt /tmp/dbt-requirements.txt
RUN python -m venv /opt/dbt-venv \
    && /opt/dbt-venv/bin/pip install --no-cache-dir -r /tmp/dbt-requirements.txt \
    && rm /tmp/dbt-requirements.txt
ENV PATH="${PATH}:/opt/dbt-venv/bin"

USER airflow
# The Snowflake provider ships with the official image; pin it to the image's constraints anyway
# so a rebuild can't silently pull an incompatible version.
RUN PY_VER="$(python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')" \
    && pip install --no-cache-dir \
    "apache-airflow==${AIRFLOW_VERSION}" \
    apache-airflow-providers-snowflake \
    --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PY_VER}.txt"
