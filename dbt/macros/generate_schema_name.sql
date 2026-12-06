{# Use the configured schema name verbatim (staging / marts) instead of dbt's
   default "<target>_<schema>" concatenation. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name if custom_schema_name is not none else target.schema }}
{%- endmacro %}
