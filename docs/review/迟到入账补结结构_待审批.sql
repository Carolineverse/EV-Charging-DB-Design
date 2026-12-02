-- User approved supplementation development and rollback acceptance on 2026-12-03.
-- Keep manual execution disabled; use the reviewed migration helper after validation.
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52960,'Supplement schema requires separate review and approval.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52961,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.SettlementSupplement') IS NOT NULL THROW 52962,'Proposed object exists; inspect first.',1;
IF OBJECT_ID('dbo.SettlementReviewCase','U') IS NULL THROW 52963,'Review case schema missing.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 CREATE TABLE dbo.SettlementSupplement(
  supplement_id uniqueidentifier NOT NULL PRIMARY KEY,
  request_id uniqueidentifier NOT NULL UNIQUE,
  review_case_id bigint NOT NULL REFERENCES dbo.SettlementReviewCase(review_case_id),
  order_id bigint NOT NULL REFERENCES dbo.ChargingOrder(order_id),
  original_settlement_id bigint NOT NULL REFERENCES dbo.SettlementStatement(settlement_id),
  source_period_month char(6) NOT NULL CHECK(TRY_CONVERT(date,source_period_month+'01',112) IS NOT NULL),
  source_gross_amount decimal(18,2) NOT NULL CHECK(source_gross_amount>0),
  source_platform_fee decimal(18,2) NOT NULL CHECK(source_platform_fee>=0),
  source_platform_rate decimal(9,6) NOT NULL CHECK(source_platform_rate BETWEEN 0 AND 1),
  supplement_amount decimal(18,2) NOT NULL CHECK(supplement_amount>0),
  source_snapshot nvarchar(max) NOT NULL CHECK(ISJSON(source_snapshot)=1),
  status varchar(10) NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','APPROVED','REJECTED','APPLIED')),
  created_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  created_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  reviewed_by bigint NULL REFERENCES dbo.SysAccount(account_id),
  reviewed_at datetime2(3) NULL,
  review_opinion nvarchar(500) NULL,
  review_evidence nvarchar(500) NULL,
  target_settlement_id bigint NULL REFERENCES dbo.SettlementStatement(settlement_id),
  applied_by bigint NULL REFERENCES dbo.SysAccount(account_id),
  applied_at datetime2(3) NULL,
  CONSTRAINT CK_SettlementSupplement_amount CHECK(supplement_amount=source_gross_amount-source_platform_fee),
  CONSTRAINT CK_SettlementSupplement_review CHECK(status='PENDING' OR
    (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by<>created_by
     AND NULLIF(LTRIM(RTRIM(review_opinion)),N'') IS NOT NULL
     AND NULLIF(LTRIM(RTRIM(review_evidence)),N'') IS NOT NULL)),
  CONSTRAINT CK_SettlementSupplement_apply CHECK(
    (status='APPLIED' AND target_settlement_id IS NOT NULL AND target_settlement_id<>original_settlement_id AND applied_by IS NOT NULL AND applied_at IS NOT NULL)
    OR (status<>'APPLIED' AND target_settlement_id IS NULL AND applied_by IS NULL AND applied_at IS NULL))
 );
 CREATE UNIQUE INDEX UX_SettlementSupplement_active_order ON dbo.SettlementSupplement(order_id) WHERE status<>'REJECTED';
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_SettlementSupplement_NoDelete ON dbo.SettlementSupplement
 INSTEAD OF DELETE AS BEGIN SET NOCOUNT ON; THROW 52964,''Supplement history cannot be deleted.'',1; END;';
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_SettlementSupplement_AppliedImmutable ON dbo.SettlementSupplement
 AFTER UPDATE AS BEGIN SET NOCOUNT ON;
 IF EXISTS(SELECT 1 FROM deleted WHERE status IN (''APPLIED'',''REJECTED''))
 THROW 52965,''Final supplements are immutable.'',1;
 IF EXISTS(SELECT 1 FROM inserted i JOIN deleted d ON i.supplement_id=d.supplement_id WHERE
 i.order_id<>d.order_id OR i.review_case_id<>d.review_case_id OR i.original_settlement_id<>d.original_settlement_id
 OR i.source_period_month<>d.source_period_month OR i.source_gross_amount<>d.source_gross_amount
 OR i.source_platform_fee<>d.source_platform_fee OR i.source_platform_rate<>d.source_platform_rate
 OR i.supplement_amount<>d.supplement_amount OR i.source_snapshot<>d.source_snapshot OR i.created_by<>d.created_by
 OR i.created_at<>d.created_at OR i.request_id<>d.request_id
 OR NOT ((d.status=''PENDING'' AND i.status IN (''APPROVED'',''REJECTED'')) OR (d.status=''APPROVED'' AND i.status=''APPLIED'')))
 THROW 52966,''Supplement source is immutable; invalid transition.'',1;
 IF EXISTS(SELECT 1 FROM inserted i LEFT JOIN dbo.SettlementDetail x
 ON x.order_id=i.order_id AND x.settlement_id=i.target_settlement_id
 WHERE i.status=''APPLIED'' AND x.detail_id IS NULL)
 THROW 52967,''Applied supplements require their receiving detail.'',1;
 END;';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
