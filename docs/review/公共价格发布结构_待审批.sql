-- Disabled review copy retained after explicit approval and successful application.
-- Applied after full rollback rehearsal; all existing prices/orders/grants preserved.
-- Do not execute again. The execution switch deliberately remains zero.
-- No formal tariff mutation, no new grants. Publisher transaction is a later change.
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52970,'Review required; do not execute this proposal.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52971,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.TariffReviewRequest','U') IS NULL OR OBJECT_ID('dbo.TariffReviewDecision','U') IS NULL
 THROW 52972,'Review schema missing.',1;
IF OBJECT_ID('dbo.PublicTariffPublication') IS NOT NULL OR OBJECT_ID('dbo.PublicTariffVersionSequence') IS NOT NULL
 THROW 52973,'Proposed object already exists; inspect first.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 -- Dedicated publisher must use the sequence for EVERY new public version.
 -- Other writers are not yet converted; coordinated writer protection is a release prerequisite.
 DECLARE @next bigint;
 SELECT @next=MAX(rule_version_id) FROM dbo.BillingRuleVersion WITH(TABLOCKX,HOLDLOCK);
 IF @next=9223372036854775807 THROW 52974,'Version ID exhausted.',1;
 SET @next=CASE WHEN @next IS NULL OR @next<0 THEN 1 ELSE @next+1 END;
 DECLARE @ddl nvarchar(max)=N'CREATE SEQUENCE dbo.PublicTariffVersionSequence AS bigint START WITH '+CONVERT(nvarchar(20),@next)+N' INCREMENT BY 1 NO CYCLE;';
 EXEC sys.sp_executesql @ddl;
 CREATE TABLE dbo.PublicTariffPublication(
  publication_id uniqueidentifier NOT NULL PRIMARY KEY,
  request_id uniqueidentifier NOT NULL UNIQUE REFERENCES dbo.TariffReviewDecision(request_id),
  published_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  published_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  new_version_id bigint NOT NULL UNIQUE REFERENCES dbo.BillingRuleVersion(rule_version_id),
  continuation_version_id bigint NOT NULL REFERENCES dbo.BillingRuleVersion(rule_version_id),
  -- Full before/after plan, reviewed snapshot, idempotency facts and approved fallback source.
  evidence_payload nvarchar(max) NOT NULL CHECK(ISJSON(evidence_payload)=1),
  CONSTRAINT CK_PublicTariffPublication_versions CHECK(new_version_id<>continuation_version_id)
 );
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_PublicTariffPublication_Immutable ON dbo.PublicTariffPublication
 INSTEAD OF UPDATE,DELETE AS BEGIN SET NOCOUNT ON; THROW 52975,''Publication receipts are immutable.'',1; END;';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
