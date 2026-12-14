-- By default dbt prefixes custom schemas with the target schema ("main_marts").
-- Use the names exactly as configured ("marts"), so queries, the dashboard
-- and the MCP server can say marts.fct_policies.
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}{{ target.schema }}{%- else -%}{{ custom_schema_name | trim }}{%- endif -%}
{%- endmacro %}
