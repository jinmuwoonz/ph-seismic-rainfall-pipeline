{% macro generate_schema_name(custom_schema_name, node) -%}
    {# Use exact schema names (staging, marts) instead of dbt's default target_custom concatenation #}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
