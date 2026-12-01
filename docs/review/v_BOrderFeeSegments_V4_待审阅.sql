CREATE OR ALTER VIEW dbo.v_BOrderFeeSegments
AS
SELECT o.order_id,
       o.opening_station_id,
       o.order_type,
       o.status AS order_status,
       o.start_time,
       o.end_time,
       o.priced_at,
       o.startup_rule_version_id,
       d.order_fee_detail_id,
       d.billing_rule_id,
       r.rule_version_id AS fee_rule_version_id,
       CONVERT(BIT, CASE
           WHEN o.order_type = 'PERSONAL' AND v.rule_version_id IS NOT NULL
            AND v.station_id = o.opening_station_id AND v.enterprise_id IS NULL
            AND v.status = 'ACTIVE' AND v.effective_from <= d.segment_start
            AND (v.effective_to IS NULL OR d.segment_end <= v.effective_to)
            AND (SELECT COUNT(*) FROM dbo.BillingRuleVersion candidate
                 WHERE candidate.station_id = o.opening_station_id AND candidate.enterprise_id IS NULL
                   AND candidate.status = 'ACTIVE' AND candidate.effective_from < d.segment_end
                   AND (candidate.effective_to IS NULL OR candidate.effective_to > d.segment_start)) = 1 THEN 1
           WHEN o.order_type <> 'PERSONAL' AND v.rule_version_id IS NOT NULL
            AND r.rule_version_id = o.startup_rule_version_id
            AND v.station_id = o.opening_station_id THEN 1 ELSE 0
       END) AS rule_version_matches,
       r.period_type,
       r.period_start_time,
       r.period_end_time,
       r.electricity_price,
       r.service_price,
       d.segment_start,
       d.segment_end,
       d.segment_energy_kwh,
       ROUND(d.segment_energy_kwh * r.electricity_price, 2) AS electricity_amount,
       ROUND(d.segment_energy_kwh * r.service_price, 2) AS service_amount_before_free,
       d.free_service_fee,
       ROUND(d.segment_energy_kwh * r.service_price, 2) - d.free_service_fee
           AS service_amount_after_free
FROM dbo.OrderFeeDetail AS d
INNER JOIN dbo.ChargingOrder AS o ON o.order_id = d.order_id
INNER JOIN dbo.BillingRule AS r ON r.billing_rule_id = d.billing_rule_id
LEFT JOIN dbo.BillingRuleVersion AS v
    ON v.rule_version_id = r.rule_version_id;
GO
