{# p5 / p50 / p95 of a column, named <prefix>_p5 etc. Continuous quantiles so
   small groups interpolate rather than snapping to an observation. #}
{% macro percentile_cols(col, prefix) -%}
    quantile_cont({{ col }}, 0.05) as {{ prefix }}_p5,
    quantile_cont({{ col }}, 0.50) as {{ prefix }}_p50,
    quantile_cont({{ col }}, 0.95) as {{ prefix }}_p95
{%- endmacro %}

{# Share of *all* tests (failures count as misses) meeting the threshold. #}
{% macro pass_rate(flag) -%}
    avg(case when {{ flag }} then 1.0 else 0.0 end)
{%- endmacro %}
