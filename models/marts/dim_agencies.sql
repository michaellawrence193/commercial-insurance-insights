-- Grain: one row per independent agency
select * from {{ ref('stg_agencies') }}
