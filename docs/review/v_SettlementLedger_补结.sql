CREATE OR ALTER VIEW dbo.v_SettlementLedger AS
SELECT s.settlement_id,s.station_id,st.station_name,op.operator_id,op.operator_name,
 s.period_month,s.platform_rate,d.detail_count,
 COALESCE(d.gross_amount,0) AS gross_amount,COALESCE(d.platform_fee,0) AS platform_fee,
 s.adjustment_amount,COALESCE(c.carryover_amount,0) AS carryover_amount,
 CAST(COALESCE(d.gross_amount,0) AS decimal(28,2))-CAST(COALESCE(d.platform_fee,0) AS decimal(28,2))
 +s.adjustment_amount+CAST(COALESCE(c.carryover_amount,0) AS decimal(28,2))
 +CAST(COALESCE(p.supplement_amount,0) AS decimal(28,2)) AS payable_amount,
 s.status,s.confirmed_at,s.completed_at,
 COALESCE(p.supplement_amount,0) AS supplement_amount,COALESCE(p.supplement_count,0) AS supplement_count
FROM dbo.SettlementStatement s
JOIN dbo.ChargingStation st ON st.station_id=s.station_id
JOIN dbo.Operator op ON op.operator_id=st.operator_id
OUTER APPLY (
 SELECT COUNT(*) detail_count,
 SUM(CASE WHEN p.supplement_id IS NULL THEN d.electricity_base+d.service_base+d.minimum_adjustment ELSE 0 END) gross_amount,
 SUM(CASE WHEN p.supplement_id IS NULL THEN CAST(ROUND((d.service_base+d.minimum_adjustment)*s2.platform_rate,2) AS decimal(19,2)) ELSE 0 END) platform_fee
 FROM dbo.SettlementDetail d JOIN dbo.SettlementStatement s2 ON s2.settlement_id=d.settlement_id
 LEFT JOIN dbo.SettlementSupplement p
 ON p.order_id=d.order_id AND p.target_settlement_id=d.settlement_id AND p.status='APPLIED'
 WHERE d.settlement_id=s.settlement_id
) d
OUTER APPLY (
 SELECT SUM(c.adjustment_amount) carryover_amount FROM dbo.SettlementCarryoverAdjustment c
 WHERE c.target_settlement_id=s.settlement_id AND c.status='APPLIED'
) c
OUTER APPLY (
 SELECT SUM(p.supplement_amount) supplement_amount,COUNT(*) supplement_count
 FROM dbo.SettlementSupplement p WHERE p.target_settlement_id=s.settlement_id AND p.status='APPLIED'
) p;
