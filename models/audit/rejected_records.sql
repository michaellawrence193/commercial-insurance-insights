-- Grain: one row per record that failed validation
-- A worklist for the owners of the source system: what to fix, and why.
select 'policies' as source_table, policy_id as record_id, dq_issue
from intermediate.int_policies_validated where dq_issue is not null

union all

select 'claims', claim_id, dq_issue
from intermediate.int_claims_validated where dq_issue is not null

union all

select 'acquisition_costs', cost_id, dq_issue
from intermediate.int_acquisition_costs_validated where dq_issue is not null

union all

select 'claim_transactions', transaction_id, dq_issue
from intermediate.int_claim_transactions_validated where dq_issue is not null
