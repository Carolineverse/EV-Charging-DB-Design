-- Review only: shared draft storage, not publication. No new grants or rates.
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52980,'Draft table requires approval.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52981,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.PublicTariffDraft') IS NOT NULL THROW 52982,'Object exists; inspect first.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 CREATE TABLE dbo.PublicTariffDraft(
  draft_id uniqueidentifier NOT NULL CONSTRAINT PK_PublicTariffDraft PRIMARY KEY,
  station_id varchar(20) NOT NULL REFERENCES dbo.ChargingStation(station_id),
  draft_payload nvarchar(max) NOT NULL,
  created_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  updated_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  created_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  updated_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  revision rowversion NOT NULL,
  CONSTRAINT CK_PublicTariffDraft_json CHECK(ISJSON(draft_payload)=1)
 );
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
