{#
    prod: models land in exactly the schema they ask for (STAGING, MARTS).
    any other target: prefix with the target schema (DEV_STAGING, DEV_MARTS)
    so dev runs never overwrite prod tables.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- elif target.name == 'prod' -%}
        {{ custom_schema_name | trim }}
    {%- else -%}
        {{ target.schema }}_{{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
