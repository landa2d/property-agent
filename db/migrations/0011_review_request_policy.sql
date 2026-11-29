-- D28 review fix L2: the agent may request a review of who pays only on a case the tenant
-- pays. A stray 'payer' request on another case would block that case's cost approval.
DROP POLICY approvals_request ON approvals;
CREATE POLICY approvals_request ON approvals FOR INSERT TO agent_app
    WITH CHECK (
        status = 'pending'
        AND EXISTS (
            SELECT 1 FROM cases k JOIN contracts c ON c.id = k.contract_id
            WHERE k.id = approvals.case_id
              AND k.tenant_id = current_tenant_id()
              AND c.owner_id = approvals.owner_id
              AND k.estimated_cost_eur = approvals.amount_eur
              AND (approvals.kind = 'cost' OR k.payer = 'tenant')
        )
    );
