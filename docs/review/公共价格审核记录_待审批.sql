-- Review only. Adds immutable submission/decision records, no rates or grants.
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52990,'Tariff review schema requires approval.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52991,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.PublicTariffDraft','U') IS NULL THROW 52992,'Shared draft table missing.',1;
IF OBJECT_ID('dbo.TariffReviewRequest') IS NOT NULL OR OBJECT_ID('dbo.TariffReviewDecision') IS NOT NULL
 THROW 52993,'Review object exists; inspect first.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 CREATE TABLE dbo.TariffReviewRequest(
  request_id uniqueidentifier NOT NULL PRIMARY KEY,
  draft_id uniqueidentifier NOT NULL REFERENCES dbo.PublicTariffDraft(draft_id),
  draft_revision binary(8) NOT NULL,
  draft_payload nvarchar(max) NOT NULL CHECK(ISJSON(draft_payload)=1),
  comparison_payload nvarchar(max) NOT NULL CHECK(ISJSON(comparison_payload)=1),
  baseline_hash char(64) NOT NULL,
  submitted_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  submitted_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  CONSTRAINT UQ_TariffReviewRequest_snapshot UNIQUE(draft_id,draft_revision,baseline_hash)
 );
 CREATE TABLE dbo.TariffReviewDecision(
  request_id uniqueidentifier NOT NULL PRIMARY KEY REFERENCES dbo.TariffReviewRequest(request_id),
  decision varchar(10) NOT NULL CHECK(decision IN ('APPROVED','REJECTED')),
  opinion nvarchar(1000) NOT NULL CHECK(LEN(LTRIM(RTRIM(opinion)))>0),
  reviewed_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  reviewed_at datetime2(3) NOT NULL DEFAULT SYSDATETIME()
 );
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_TariffReviewRequest_Immutable ON dbo.TariffReviewRequest
 INSTEAD OF UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 52994,''Review submissions are immutable.'',1; END;';
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_TariffReviewDecision_Immutable ON dbo.TariffReviewDecision
 INSTEAD OF UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 52995,''Review decisions are immutable.'',1; END;';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
