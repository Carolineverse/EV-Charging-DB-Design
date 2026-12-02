CREATE OR ALTER VIEW dbo.v_SettlementOrderIncome AS
SELECT d.*, COALESCE(p.source_platform_rate,s.platform_rate) AS platform_rate,
       p.supplement_id,p.source_period_month
FROM dbo.SettlementDetail d
JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
LEFT JOIN dbo.SettlementSupplement p ON p.order_id=d.order_id
 AND p.target_settlement_id=d.settlement_id AND p.status='APPLIED';
