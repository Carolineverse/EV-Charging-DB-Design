-- Only the concrete inspection evidence amendment; no parts inventory.
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52980,'Approve inspection evidence migration first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52981,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.DeviceInspectionEvidence') IS NOT NULL OR OBJECT_ID('dbo.DeviceInspectionAlarm') IS NOT NULL
 THROW 52982,'Inspection objects exist; inspect before repeating.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 CREATE TABLE dbo.DeviceInspectionEvidence(
  asset_case_id bigint NOT NULL PRIMARY KEY REFERENCES dbo.DeviceAssetCase(asset_case_id),
  request_id uniqueidentifier NOT NULL UNIQUE,
  inspected_at datetime2(3) NOT NULL,
  inspection_result varchar(12) NOT NULL CHECK(inspection_result IN ('NORMAL','ABNORMAL','INCOMPLETE')),
  reason nvarchar(300) NOT NULL DEFAULT N'',
  CONSTRAINT CK_DeviceInspectionEvidence_reason CHECK(inspection_result='NORMAL' OR LEN(LTRIM(RTRIM(reason)))>0)
 );
 CREATE TABLE dbo.DeviceInspectionAlarm(
  link_id bigint IDENTITY(1,1) NOT NULL PRIMARY KEY,
  asset_case_id bigint NOT NULL REFERENCES dbo.DeviceInspectionEvidence(asset_case_id),
  alarm_id bigint NOT NULL REFERENCES dbo.Alarm(alarm_id),
  request_id uniqueidentifier NOT NULL UNIQUE,
  linked_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  linked_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  evidence nvarchar(500) NOT NULL CHECK(LEN(LTRIM(RTRIM(evidence)))>0),
  CONSTRAINT UX_DeviceInspectionAlarm_fact UNIQUE(asset_case_id,alarm_id)
 );
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_DeviceInspectionEvidence_immutable ON dbo.DeviceInspectionEvidence
 INSTEAD OF UPDATE,DELETE AS BEGIN SET NOCOUNT ON; THROW 52983,''Inspection evidence is append only.'',1; END;';
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_DeviceInspectionAlarm_immutable ON dbo.DeviceInspectionAlarm
 INSTEAD OF UPDATE,DELETE AS BEGIN SET NOCOUNT ON; THROW 52984,''Inspection links are append only.'',1; END;';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
