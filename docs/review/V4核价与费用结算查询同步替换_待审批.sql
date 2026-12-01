-- REVIEW ONLY. Supersedes the one-procedure draft. No data updates or new permissions.
-- User approval required for the two additional view definitions.
SET XACT_ABORT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52970,'Coordinated V4 deployment requires approval.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52971,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.usp_PriceChargingOrder') IS NULL OR CONVERT(varchar(64),HASHBYTES('SHA2_256',OBJECT_DEFINITION(OBJECT_ID('dbo.usp_PriceChargingOrder'))),2)<>'5D5152D70705E5FEBD3726DFA88A9B19ADE652276B720D4193A8F3A061926DC2'
 THROW 52972,'Baseline changed: usp_PriceChargingOrder. Inspect before applying.',1;
IF OBJECT_ID('dbo.v_BOrderFeeSegments') IS NULL OR CONVERT(varchar(64),HASHBYTES('SHA2_256',OBJECT_DEFINITION(OBJECT_ID('dbo.v_BOrderFeeSegments'))),2)<>'B9DFAB0487AF663F0B3545D0D84873A658B39C538B9339A14067163218B02494'
 THROW 52972,'Baseline changed: v_BOrderFeeSegments. Inspect before applying.',1;
IF OBJECT_ID('dbo.v_OrderSettlementSource') IS NULL OR CONVERT(varchar(64),HASHBYTES('SHA2_256',OBJECT_DEFINITION(OBJECT_ID('dbo.v_OrderSettlementSource'))),2)<>'81482177A30832B34AE8A1716F9C29C6C51DD254430F1EB0E03401E76EB80F25'
 THROW 52972,'Baseline changed: v_OrderSettlementSource. Inspect before applying.',1;
SELECT * INTO #PreviousFeeView FROM dbo.v_BOrderFeeSegments;
SELECT * INTO #PreviousSettlementView FROM dbo.v_OrderSettlementSource;
-- Normalize only the transient SYSDATETIME() projection in temporary snapshots.
UPDATE #PreviousSettlementView SET eligibility_checked_at='20000101';
BEGIN TRY
 BEGIN TRANSACTION;
 EXEC sys.sp_executesql N'CREATE OR ALTER PROCEDURE dbo.usp_PriceChargingOrder
    @order_id BIGINT,
    @discount_amount DECIMAL(12,2) = 0
AS
BEGIN
    SET NOCOUNT ON;

    IF @@TRANCOUNT = 0
    BEGIN
        SELECT ''TRANSACTION_REQUIRED'' AS result_code,
               N''核价必须在调用方事务中执行。'' AS message;
        RETURN;
    END;

    DECLARE @order_type VARCHAR(20);
    DECLARE @opening_station_id VARCHAR(20);
    DECLARE @start_time DATETIME2(3);
    DECLARE @end_time DATETIME2(3);
    DECLARE @energy_kwh DECIMAL(10,3);
    DECLARE @status VARCHAR(20);
    DECLARE @stored_gross_amount DECIMAL(12,2);
    DECLARE @stored_minimum_adjustment DECIMAL(12,2);
    DECLARE @stored_discount DECIMAL(12,2);
    DECLARE @startup_rule_version_id BIGINT;
    DECLARE @priced_at DATETIME2(3);

    SELECT @order_type = order_type,
           @opening_station_id = opening_station_id,
           @start_time = start_time,
           @end_time = end_time,
           @energy_kwh = energy_kwh,
           @status = status,
           @stored_gross_amount = gross_amount,
           @stored_minimum_adjustment = minimum_adjustment,
           @stored_discount = discount_amount,
           @startup_rule_version_id = startup_rule_version_id,
           @priced_at = priced_at
    FROM dbo.ChargingOrder WITH (UPDLOCK, HOLDLOCK)
    WHERE order_id = @order_id;

    IF @status IS NULL
    BEGIN
        SELECT ''ORDER_NOT_FOUND'' AS result_code,
               N''订单不存在。'' AS message;
        RETURN;
    END;

    IF @order_type <> ''PERSONAL''
    BEGIN
        SELECT ''UNSUPPORTED_ORDER_TYPE'' AS result_code,
               N''当前核价过程仅支持个人订单。'' AS message;
        RETURN;
    END;

    IF @start_time IS NULL OR @end_time IS NULL OR @end_time < @start_time
       OR @startup_rule_version_id IS NULL
       OR (@priced_at IS NULL AND @status NOT IN (''CHARGING'', ''PENDING_PAYMENT''))
    BEGIN
        SELECT ''ORDER_NOT_READY'' AS result_code,
               N''订单缺少确认时间或冻结计费版本，或订单状态不可核价。'' AS message;
        RETURN;
    END;

    IF @discount_amount IS NULL OR @discount_amount < 0
    BEGIN
        SELECT ''DISCOUNT_INVALID'' AS result_code,
               N''优惠金额不得为空或为负数。'' AS message;
        RETURN;
    END;

    DECLARE @version_station_id VARCHAR(20);
    DECLARE @version_enterprise_id VARCHAR(20);
    DECLARE @free_minutes INT;
    DECLARE @minimum_amount DECIMAL(12,2);
    DECLARE @effective_from DATETIME2(3);
    DECLARE @effective_to DATETIME2(3);

    SELECT @version_station_id = station_id,
           @version_enterprise_id = enterprise_id,
           @free_minutes = free_minutes,
           @minimum_amount = minimum_amount,
           @effective_from = effective_from,
           @effective_to = effective_to
    FROM dbo.BillingRuleVersion WITH (HOLDLOCK)
    WHERE rule_version_id = @startup_rule_version_id;

    IF @version_station_id IS NULL
       OR @version_station_id <> @opening_station_id
       OR @version_enterprise_id IS NOT NULL
       OR @start_time < @effective_from
       OR (@effective_to IS NOT NULL AND @start_time >= @effective_to)
    BEGIN
        SELECT ''PRICING_RULE_MISMATCH'' AS result_code,
               N''冻结计费版本不存在、不适用于该场站/订单，或在开单时尚未生效。'' AS message;
        RETURN;
    END;

    CREATE TABLE #FeeSegments
    (
        order_fee_detail_id BIGINT NOT NULL PRIMARY KEY,
        segment_start DATETIME2(3) NOT NULL,
        segment_end DATETIME2(3) NOT NULL,
        segment_energy_kwh DECIMAL(10,3) NOT NULL,
        free_service_fee DECIMAL(12,2) NOT NULL,
        rule_version_id BIGINT NOT NULL,
        electricity_price DECIMAL(10,4) NOT NULL,
        service_price DECIMAL(10,4) NOT NULL,
        period_start_time TIME(0) NOT NULL,
        period_end_time TIME(0) NOT NULL
    );

    INSERT INTO #FeeSegments
        (order_fee_detail_id, segment_start, segment_end, segment_energy_kwh,
         free_service_fee, rule_version_id, electricity_price, service_price,
         period_start_time, period_end_time)
    SELECT d.order_fee_detail_id,
           d.segment_start,
           d.segment_end,
           d.segment_energy_kwh,
           d.free_service_fee,
           r.rule_version_id,
           r.electricity_price,
           r.service_price,
           r.period_start_time,
           r.period_end_time
    FROM dbo.OrderFeeDetail AS d WITH (HOLDLOCK)
    JOIN dbo.BillingRule AS r WITH (HOLDLOCK)
      ON r.billing_rule_id = d.billing_rule_id
    WHERE d.order_id = @order_id;

    IF @energy_kwh <> 0 AND NOT EXISTS (SELECT 1 FROM #FeeSegments)
    BEGIN
        SELECT ''PRICING_INPUT_INSUFFICIENT'' AS result_code,
               N''计费输入不足：缺少可信的费用段电量。'' AS message;
        RETURN;
    END;

    DECLARE @allocated_energy DECIMAL(38,3);
    SELECT @allocated_energy = COALESCE(SUM(segment_energy_kwh), 0)
    FROM #FeeSegments;

    IF @allocated_energy <> @energy_kwh
    BEGIN
        SELECT ''PRICING_INPUT_INSUFFICIENT'' AS result_code,
               N''计费输入不足：分段电量合计与订单核定电量不一致。'' AS message;
        RETURN;
    END;

    IF EXISTS (
        SELECT 1
        FROM #FeeSegments
        WHERE (@priced_at IS NULL AND (NOT EXISTS (
                SELECT 1 FROM dbo.BillingRuleVersion v WITH (HOLDLOCK)
                WHERE v.rule_version_id = #FeeSegments.rule_version_id
                  AND v.station_id = @opening_station_id AND v.enterprise_id IS NULL
                  AND v.status = ''ACTIVE'' AND v.effective_from <= #FeeSegments.segment_start
                  AND (v.effective_to IS NULL OR #FeeSegments.segment_end <= v.effective_to)
              )
           OR (SELECT COUNT(*) FROM dbo.BillingRuleVersion v WITH (HOLDLOCK)
               WHERE v.station_id = @opening_station_id AND v.enterprise_id IS NULL AND v.status = ''ACTIVE''
                 AND v.effective_from < #FeeSegments.segment_end
                 AND (v.effective_to IS NULL OR v.effective_to > #FeeSegments.segment_start)) <> 1))
           OR NOT (
                (period_start_time < period_end_time
                 AND CONVERT(date, segment_start) = CONVERT(date, segment_end)
                 AND CONVERT(time(0), segment_start) >= period_start_time
                 AND CONVERT(time(0), segment_end) <= period_end_time)
                OR
                (period_start_time > period_end_time
                 AND CONVERT(date, segment_start) = CONVERT(date, segment_end)
                 AND (CONVERT(time(0), segment_start) >= period_start_time
                      OR CONVERT(time(0), segment_end) <= period_end_time))
                OR
                (period_start_time > period_end_time
                 AND CONVERT(date, segment_end) = DATEADD(day, 1, CONVERT(date, segment_start))
                 AND CONVERT(time(0), segment_start) >= period_start_time
                 AND CONVERT(time(0), segment_end) <= period_end_time)
           )
    )
    BEGIN
        SELECT ''PRICING_RULE_MISMATCH'' AS result_code,
               N''费用段引用了错误版本或不适用的计费时段。'' AS message;
        RETURN;
    END;

    IF EXISTS (
        SELECT 1
        FROM
        (
            SELECT segment_start,
                   segment_end,
                   ROW_NUMBER() OVER (ORDER BY segment_start, order_fee_detail_id) AS row_no,
                   LAG(segment_end) OVER (ORDER BY segment_start, order_fee_detail_id) AS previous_end
            FROM #FeeSegments
        ) AS ordered_segments
        WHERE segment_end <= segment_start
           OR (row_no = 1 AND segment_start <> @start_time)
           OR (row_no > 1 AND segment_start <> previous_end)
    )
       OR (EXISTS (SELECT 1 FROM #FeeSegments)
           AND (SELECT MAX(segment_end) FROM #FeeSegments) <> @end_time)
    BEGIN
        SELECT ''FEE_SEGMENTS_INVALID'' AS result_code,
               N''费用段必须按时间连续覆盖订单区间，不能断档或重叠。'' AS message;
        RETURN;
    END;

    IF EXISTS (
        SELECT 1
        FROM #FeeSegments
        WHERE free_service_fee < 0
           OR free_service_fee > ROUND(segment_energy_kwh * service_price, 2)
    )
    BEGIN
        SELECT ''FEE_SEGMENTS_INVALID'' AS result_code,
               N''分段免费服务费不得为负或超过该段折前服务费。'' AS message;
        RETURN;
    END;

    DECLARE @electricity_base DECIMAL(12,2);
    DECLARE @service_before_free DECIMAL(12,2);
    DECLARE @free_service_fee DECIMAL(12,2);
    DECLARE @service_base DECIMAL(12,2);
    DECLARE @minimum_adjustment DECIMAL(12,2);
    DECLARE @gross_amount DECIMAL(12,2);
    DECLARE @payable_amount DECIMAL(12,2);

    SELECT @electricity_base = COALESCE(CAST(SUM(ROUND(segment_energy_kwh * electricity_price, 2)) AS DECIMAL(12,2)), 0),
           @service_before_free = COALESCE(CAST(SUM(ROUND(segment_energy_kwh * service_price, 2)) AS DECIMAL(12,2)), 0),
           @free_service_fee = COALESCE(CAST(SUM(free_service_fee) AS DECIMAL(12,2)), 0)
    FROM #FeeSegments;

    SET @service_base = @service_before_free - @free_service_fee;
    IF @service_base < 0
    BEGIN
        SELECT ''FEE_SEGMENTS_INVALID'' AS result_code,
               N''免费服务费合计超过折前服务费。'' AS message;
        RETURN;
    END;

    SET @minimum_adjustment =
        CASE WHEN @energy_kwh > 0 AND @minimum_amount > @electricity_base + @service_base
             THEN @minimum_amount - @electricity_base - @service_base
             ELSE 0 END;
    SET @gross_amount = @electricity_base + @service_base + @minimum_adjustment;

    IF @discount_amount > CASE WHEN @priced_at IS NULL THEN @service_base + @minimum_adjustment ELSE @gross_amount END
    BEGIN
        SELECT ''DISCOUNT_INVALID'' AS result_code,
               N''平台券不得抵扣电费或超过服务费及起步补差。'' AS message;
        RETURN;
    END;

    SET @payable_amount = @gross_amount - @discount_amount;

    IF @priced_at IS NOT NULL
    BEGIN
        IF @discount_amount <> @stored_discount
           OR @gross_amount <> @stored_gross_amount
           OR @minimum_adjustment <> @stored_minimum_adjustment
        BEGIN
            SELECT ''PRICING_ALREADY_FINALIZED'' AS result_code,
                   N''订单已使用不同优惠或费用事实发生变化，不能重复核价。'' AS message;
            RETURN;
        END;

        SELECT ''OK'' AS result_code,
               N'''' AS message,
               @electricity_base AS electricity_base,
               @service_before_free AS service_before_free,
               @free_service_fee AS free_service_fee,
               @service_base AS service_base,
               @minimum_adjustment AS minimum_adjustment,
               @gross_amount AS gross_amount,
               @discount_amount AS discount_amount,
               @payable_amount AS payable_amount,
               @free_minutes AS free_minutes_applied,
               CAST(1 AS BIT) AS is_idempotent;
        RETURN;
    END;

    UPDATE dbo.ChargingOrder
    SET gross_amount = @gross_amount,
        minimum_adjustment = @minimum_adjustment,
        discount_amount = @discount_amount,
        status = ''PENDING_PAYMENT'',
        priced_at = SYSDATETIME(),
        updated_at = SYSDATETIME()
    WHERE order_id = @order_id
      AND priced_at IS NULL;

    SELECT ''OK'' AS result_code,
           N'''' AS message,
           @electricity_base AS electricity_base,
           @service_before_free AS service_before_free,
           @free_service_fee AS free_service_fee,
           @service_base AS service_base,
           @minimum_adjustment AS minimum_adjustment,
           @gross_amount AS gross_amount,
           @discount_amount AS discount_amount,
           @payable_amount AS payable_amount,
           @free_minutes AS free_minutes_applied,
           CAST(0 AS BIT) AS is_idempotent;
END;';
 EXEC sys.sp_executesql N'CREATE OR ALTER VIEW dbo.v_BOrderFeeSegments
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
           WHEN o.order_type = ''PERSONAL'' AND v.rule_version_id IS NOT NULL
            AND v.station_id = o.opening_station_id AND v.enterprise_id IS NULL
            AND v.status = ''ACTIVE'' AND v.effective_from <= d.segment_start
            AND (v.effective_to IS NULL OR d.segment_end <= v.effective_to)
            AND (SELECT COUNT(*) FROM dbo.BillingRuleVersion candidate
                 WHERE candidate.station_id = o.opening_station_id AND candidate.enterprise_id IS NULL
                   AND candidate.status = ''ACTIVE'' AND candidate.effective_from < d.segment_end
                   AND (candidate.effective_to IS NULL OR candidate.effective_to > d.segment_start)) = 1 THEN 1
           WHEN o.order_type <> ''PERSONAL'' AND v.rule_version_id IS NOT NULL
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
    ON v.rule_version_id = r.rule_version_id;';
 EXEC sys.sp_executesql N'CREATE OR ALTER VIEW dbo.v_OrderSettlementSource
AS
WITH order_context AS
(
    SELECT o.order_id,
           o.order_type,
           o.user_id,
           o.gun_id,
           o.binding_id,
           o.start_time,
           o.end_time,
           o.energy_kwh,
           o.status,
           o.gross_amount,
           o.minimum_adjustment,
           o.discount_amount,
           o.paid_amount,
           o.refund_amount,
           o.opening_station_id,
           o.settled_at,
           o.startup_rule_version_id,
           o.priced_at,
           c.enterprise_id,
           b.fleet_member_id,
           b.vehicle_id
    FROM dbo.ChargingOrder AS o
    LEFT JOIN dbo.EnterpriseCardBinding AS b ON b.binding_id = o.binding_id
    LEFT JOIN dbo.EnterpriseCard AS c ON c.enterprise_card_id = b.enterprise_card_id
), fee_by_order AS
(
    SELECT o.order_id,
           COUNT_BIG(*) AS fee_segment_count,
           SUM(d.segment_energy_kwh) AS fee_energy_kwh,
           SUM(ROUND(d.segment_energy_kwh * r.electricity_price, 2)) AS electricity_base,
           SUM(ROUND(d.segment_energy_kwh * r.service_price, 2) - d.free_service_fee)
               AS service_base,
           SUM(d.free_service_fee) AS free_service_fee_total,
           SUM(CASE
               WHEN (o.order_type <> ''PERSONAL'' AND r.rule_version_id <> o.startup_rule_version_id)
                 OR (o.order_type = ''PERSONAL'' AND (
                     v.status <> ''ACTIVE'' OR v.effective_from > d.segment_start
                     OR (v.effective_to IS NOT NULL AND d.segment_end > v.effective_to)
                     OR personal_versions.match_count <> 1))
                 OR v.rule_version_id IS NULL
                 OR v.station_id <> o.opening_station_id
                 OR (o.order_type = ''PERSONAL'' AND v.enterprise_id IS NOT NULL)
                 OR (o.order_type = ''ENTERPRISE''
                     AND (o.enterprise_id IS NULL OR v.enterprise_id <> o.enterprise_id))
               THEN 1 ELSE 0
           END) AS invalid_fee_rule_count
    FROM order_context AS o
    INNER JOIN dbo.OrderFeeDetail AS d ON d.order_id = o.order_id
    INNER JOIN dbo.BillingRule AS r ON r.billing_rule_id = d.billing_rule_id
    LEFT JOIN dbo.BillingRuleVersion AS v ON v.rule_version_id = r.rule_version_id
    OUTER APPLY (
        SELECT COUNT(*) AS match_count FROM dbo.BillingRuleVersion candidate
        WHERE candidate.station_id = o.opening_station_id AND candidate.enterprise_id IS NULL
          AND candidate.status = ''ACTIVE'' AND candidate.effective_from < d.segment_end
          AND (candidate.effective_to IS NULL OR candidate.effective_to > d.segment_start)
    ) AS personal_versions
    GROUP BY o.order_id
), payment_by_order AS
(
    SELECT order_id,
           COUNT_BIG(*) AS payment_record_count,
           SUM(pay_amount) AS payment_amount,
           SUM(refund_amount) AS payment_refund_amount
    FROM dbo.PaymentRecord
    GROUP BY order_id
), refund_by_order AS
(
    SELECT p.order_id,
           COUNT_BIG(*) AS refund_record_count,
           SUM(CASE WHEN r.status = ''SUCCESS'' THEN r.refund_amount ELSE 0 END)
               AS successful_refund_amount,
           SUM(CASE WHEN r.status = ''PROCESSING'' THEN r.refund_amount ELSE 0 END)
               AS processing_refund_amount,
           SUM(CASE WHEN r.status = ''FAILED'' THEN r.refund_amount ELSE 0 END)
               AS failed_refund_amount,
           SUM(CASE WHEN r.status = ''CANCELLED'' THEN r.refund_amount ELSE 0 END)
               AS cancelled_refund_amount
    FROM dbo.PaymentRecord AS p
    INNER JOIN dbo.RefundRecord AS r ON r.payment_id = p.payment_id
    GROUP BY p.order_id
), enterprise_receipt AS
(
    SELECT d.order_id,
           d.payable_amount,
           d.energy_kwh,
           d.fleet_member_id,
           d.vehicle_id,
           s.enterprise_id,
           s.billing_period_start,
           s.confirmed_at,
           s.paid_at,
           s.payment_reference
    FROM dbo.EnterpriseSettlementDetail AS d
    INNER JOIN dbo.EnterpriseSettlement AS s
        ON s.enterprise_settlement_id = d.enterprise_settlement_id
), source_rows AS
(
SELECT o.order_id,
       o.opening_station_id,
       o.end_time AS ended_at_snapshot,
       CASE WHEN o.end_time IS NOT NULL AND o.priced_at IS NOT NULL
                  AND o.energy_kwh > 0 AND f.fee_segment_count > 0
                  AND f.fee_energy_kwh = o.energy_kwh
                  AND f.invalid_fee_rule_count = 0
                  AND o.gross_amount = f.electricity_base + f.service_base + o.minimum_adjustment
            THEN o.energy_kwh END AS energy_snapshot,
       CASE WHEN o.priced_at IS NOT NULL AND f.fee_segment_count > 0
                  AND f.fee_energy_kwh = o.energy_kwh
                  AND f.invalid_fee_rule_count = 0
                  AND o.gross_amount = f.electricity_base + f.service_base + o.minimum_adjustment
            THEN f.electricity_base END AS electricity_base,
       CASE WHEN o.priced_at IS NOT NULL AND f.fee_segment_count > 0
                  AND f.fee_energy_kwh = o.energy_kwh
                  AND f.invalid_fee_rule_count = 0
                  AND o.gross_amount = f.electricity_base + f.service_base + o.minimum_adjustment
            THEN f.service_base END AS service_base,
       CASE WHEN o.priced_at IS NOT NULL AND f.fee_segment_count > 0
                  AND f.fee_energy_kwh = o.energy_kwh
                  AND f.invalid_fee_rule_count = 0
                  AND o.gross_amount = f.electricity_base + f.service_base + o.minimum_adjustment
            THEN o.minimum_adjustment END AS minimum_adjustment,
       o.settled_at AS settled_at_snapshot,
       o.order_type AS settlement_source,
       CONVERT(DATETIME2(3), SYSDATETIME()) AS eligibility_checked_at,
       CASE
           WHEN o.order_type = ''ENTERPRISE'' THEN ''NONE''
           WHEN COALESCE(r.successful_refund_amount, 0) = 0
            AND COALESCE(r.processing_refund_amount, 0) = 0
            AND COALESCE(r.refund_record_count, 0) = 0 THEN ''NONE''
           WHEN COALESCE(r.successful_refund_amount, 0) = 0
            AND COALESCE(r.processing_refund_amount, 0) = 0 THEN ''FAILED_CANCELLED''
           ELSE NULL
       END AS refund_state_snapshot,
       CASE WHEN o.priced_at IS NOT NULL THEN o.gross_amount END AS gross_amount,
       CASE WHEN o.priced_at IS NOT NULL THEN o.discount_amount END AS discount_amount,
       CASE WHEN o.priced_at IS NOT NULL THEN o.gross_amount - o.discount_amount END AS payable_amount,
       o.paid_amount,
       COALESCE(p.payment_record_count, 0) AS payment_record_count,
       COALESCE(p.payment_amount, 0) AS payment_amount,
       o.refund_amount AS order_refund_amount,
       COALESCE(p.payment_refund_amount, 0) AS payment_refund_amount,
       COALESCE(r.refund_record_count, 0) AS refund_record_count,
       COALESCE(r.successful_refund_amount, 0) AS successful_refund_amount,
       COALESCE(r.processing_refund_amount, 0) AS processing_refund_amount,
       COALESCE(r.failed_refund_amount, 0) AS failed_refund_amount,
       COALESCE(r.cancelled_refund_amount, 0) AS cancelled_refund_amount,
       CASE WHEN o.order_type = ''ENTERPRISE'' THEN CONVERT(BIT, 1) ELSE CONVERT(BIT, 0) END
           AS enterprise_refund_check_required,
       CASE WHEN e.order_id IS NOT NULL
                  AND e.enterprise_id = o.enterprise_id
                  AND e.fleet_member_id = o.fleet_member_id
                  AND e.vehicle_id = o.vehicle_id
                  AND e.confirmed_at IS NOT NULL
                  AND e.paid_at IS NOT NULL
                  AND e.paid_at >= o.settled_at
                  AND e.billing_period_start = DATEFROMPARTS(YEAR(o.end_time), MONTH(o.end_time), 1)
                  AND NULLIF(LTRIM(RTRIM(e.payment_reference)), '''') IS NOT NULL
                  AND e.energy_kwh = o.energy_kwh
                  AND e.payable_amount = o.gross_amount - o.discount_amount
            THEN CONVERT(BIT, 1) ELSE CONVERT(BIT, 0) END AS enterprise_receipt_verified,
       CASE
           WHEN o.end_time IS NULL THEN ''MISSING_END_TIME''
           WHEN o.priced_at IS NULL THEN ''NOT_PRICED''
           WHEN o.energy_kwh = 0 THEN ''ZERO_ENERGY_EVIDENCE_REQUIRED''
           WHEN f.fee_segment_count IS NULL
             OR f.fee_energy_kwh <> o.energy_kwh
             OR f.invalid_fee_rule_count <> 0
             OR o.gross_amount <> f.electricity_base + f.service_base + o.minimum_adjustment
               THEN ''FEE_INPUT_MISMATCH''
           WHEN o.status <> ''PAID'' OR o.settled_at IS NULL THEN ''NOT_SETTLED''
           WHEN o.order_type = ''PERSONAL''
            AND COALESCE(p.payment_amount, 0) <> o.paid_amount THEN ''PAYMENT_TOTAL_MISMATCH''
           WHEN o.order_type = ''PERSONAL''
            AND o.paid_amount < o.gross_amount - o.discount_amount THEN ''PAYMENT_INSUFFICIENT''
           WHEN o.order_type = ''PERSONAL''
            AND (COALESCE(p.payment_refund_amount, 0) <> o.refund_amount
                 OR COALESCE(r.successful_refund_amount, 0) <> o.refund_amount)
               THEN ''REFUND_TOTAL_MISMATCH''
           WHEN o.order_type = ''PERSONAL''
            AND COALESCE(r.processing_refund_amount, 0) > 0 THEN ''REFUND_PROCESSING''
           WHEN o.order_type = ''PERSONAL''
            AND COALESCE(r.successful_refund_amount, 0) > 0 THEN ''PRE_SETTLE_REFUND''
           WHEN o.order_type = ''ENTERPRISE'' AND e.order_id IS NULL THEN ''ENTERPRISE_RECEIPT_MISSING''
           WHEN o.order_type = ''ENTERPRISE''
            AND NOT (e.enterprise_id = o.enterprise_id
                 AND e.fleet_member_id = o.fleet_member_id
                 AND e.vehicle_id = o.vehicle_id
                 AND e.confirmed_at IS NOT NULL AND e.paid_at IS NOT NULL
                 AND e.paid_at >= o.settled_at
                 AND e.billing_period_start = DATEFROMPARTS(YEAR(o.end_time), MONTH(o.end_time), 1)
                 AND NULLIF(LTRIM(RTRIM(e.payment_reference)), '''') IS NOT NULL
                 AND e.energy_kwh = o.energy_kwh
                 AND e.payable_amount = o.gross_amount - o.discount_amount)
               THEN ''ENTERPRISE_RECEIPT_MISMATCH''
           WHEN o.order_type = ''ENTERPRISE'' THEN ''ENTERPRISE_REFUND_CHECK_REQUIRED''
           ELSE NULL
       END AS eligibility_reason,
       CASE
           WHEN o.end_time IS NULL OR o.priced_at IS NULL OR o.energy_kwh = 0
             OR f.fee_segment_count IS NULL OR f.fee_energy_kwh <> o.energy_kwh
             OR f.invalid_fee_rule_count <> 0
             OR o.gross_amount <> f.electricity_base + f.service_base + o.minimum_adjustment
             OR o.status <> ''PAID'' OR o.settled_at IS NULL THEN ''INELIGIBLE''
           WHEN o.order_type = ''PERSONAL''
            AND (COALESCE(p.payment_amount, 0) <> o.paid_amount
                 OR o.paid_amount < o.gross_amount - o.discount_amount
                 OR COALESCE(p.payment_refund_amount, 0) <> o.refund_amount
                 OR COALESCE(r.successful_refund_amount, 0) <> o.refund_amount
                 OR COALESCE(r.processing_refund_amount, 0) > 0
                 OR COALESCE(r.successful_refund_amount, 0) > 0) THEN ''INELIGIBLE''
           WHEN o.order_type = ''ENTERPRISE'' AND e.order_id IS NULL THEN ''INELIGIBLE''
           WHEN o.order_type = ''ENTERPRISE''
            AND NOT (e.enterprise_id = o.enterprise_id
                 AND e.fleet_member_id = o.fleet_member_id
                 AND e.vehicle_id = o.vehicle_id
                 AND e.confirmed_at IS NOT NULL AND e.paid_at IS NOT NULL
                 AND e.paid_at >= o.settled_at
                 AND e.billing_period_start = DATEFROMPARTS(YEAR(o.end_time), MONTH(o.end_time), 1)
                 AND NULLIF(LTRIM(RTRIM(e.payment_reference)), '''') IS NOT NULL
                 AND e.energy_kwh = o.energy_kwh
                 AND e.payable_amount = o.gross_amount - o.discount_amount) THEN ''INELIGIBLE''
           WHEN o.order_type = ''ENTERPRISE'' THEN ''REVIEW_REQUIRED''
           ELSE ''ELIGIBLE''
       END AS eligibility_status,
       CASE WHEN e.order_id IS NOT NULL THEN e.payable_amount END AS enterprise_receipt_amount,
       CASE WHEN e.order_id IS NOT NULL THEN e.billing_period_start END
           AS enterprise_receipt_billing_period_start,
       CASE WHEN e.order_id IS NOT NULL THEN e.paid_at END AS enterprise_receipt_paid_at
FROM order_context AS o
LEFT JOIN fee_by_order AS f ON f.order_id = o.order_id
LEFT JOIN payment_by_order AS p ON p.order_id = o.order_id
LEFT JOIN refund_by_order AS r ON r.order_id = o.order_id
LEFT JOIN enterprise_receipt AS e ON e.order_id = o.order_id
), source_contract AS
(
    SELECT base_rows.order_id,
           base_rows.opening_station_id AS station_id,
           base_rows.settlement_source,
           base_rows.ended_at_snapshot AS ended_at,
           base_rows.settled_at_snapshot AS settled_at,
           base_rows.energy_snapshot AS energy_kwh,
           base_rows.electricity_base,
           base_rows.service_base,
           base_rows.minimum_adjustment,
           base_rows.refund_state_snapshot,
           CONVERT(BIT, CASE
               WHEN base_rows.eligibility_status = ''ELIGIBLE'' THEN 1
               WHEN base_rows.eligibility_status = ''REVIEW_REQUIRED''
                AND base_rows.enterprise_receipt_verified = 1 THEN 1
               ELSE 0
           END) AS is_settleable,
           CASE
               WHEN base_rows.eligibility_status = ''ELIGIBLE'' THEN NULL
               WHEN base_rows.eligibility_status = ''REVIEW_REQUIRED''
                AND base_rows.enterprise_receipt_verified = 1 THEN NULL
               ELSE COALESCE(base_rows.eligibility_reason, base_rows.eligibility_status)
           END AS unsettleable_reason,
           base_rows.opening_station_id,
           base_rows.ended_at_snapshot,
           base_rows.energy_snapshot,
           base_rows.settled_at_snapshot,
           base_rows.eligibility_checked_at,
           base_rows.gross_amount,
           base_rows.discount_amount,
           base_rows.payable_amount,
           base_rows.paid_amount,
           base_rows.payment_record_count,
           base_rows.payment_amount,
           base_rows.order_refund_amount,
           base_rows.payment_refund_amount,
           base_rows.refund_record_count,
           base_rows.successful_refund_amount,
           base_rows.processing_refund_amount,
           base_rows.failed_refund_amount,
           base_rows.cancelled_refund_amount,
           base_rows.enterprise_refund_check_required,
           base_rows.enterprise_receipt_verified,
           base_rows.eligibility_reason,
           base_rows.eligibility_status,
           base_rows.enterprise_receipt_amount,
           base_rows.enterprise_receipt_billing_period_start,
           base_rows.enterprise_receipt_paid_at
    FROM
    (
        SELECT * FROM source_rows
    ) AS base_rows
)
SELECT *
FROM source_contract;';
 SELECT * INTO #CurrentSettlementView FROM dbo.v_OrderSettlementSource;
 UPDATE #CurrentSettlementView SET eligibility_checked_at='20000101';
 IF EXISTS(SELECT * FROM #PreviousFeeView EXCEPT SELECT * FROM dbo.v_BOrderFeeSegments)
 OR EXISTS(SELECT * FROM dbo.v_BOrderFeeSegments EXCEPT SELECT * FROM #PreviousFeeView)
 OR EXISTS(SELECT * FROM #PreviousSettlementView EXCEPT SELECT * FROM #CurrentSettlementView)
 OR EXISTS(SELECT * FROM #CurrentSettlementView EXCEPT SELECT * FROM #PreviousSettlementView)
 THROW 52973,'Existing order view results changed; deployment rolled back.',1;
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
