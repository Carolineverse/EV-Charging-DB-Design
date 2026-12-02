-- Concrete additive proposal. Do not enable without explicit approval.
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52990,'Approve structured repair evidence first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52991,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.WorkOrderRepairSubmission') IS NOT NULL OR OBJECT_ID('dbo.WorkOrderPartItem') IS NOT NULL
 THROW 52992,'Repair evidence exists; inspect before repeating.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 CREATE TABLE dbo.WorkOrderRepairSubmission(
  submission_id uniqueidentifier NOT NULL PRIMARY KEY,
  request_id uniqueidentifier NOT NULL UNIQUE,
  work_order_id bigint NOT NULL REFERENCES dbo.WorkOrder(work_order_id),
  submitted_by bigint NOT NULL REFERENCES dbo.SysAccount(account_id),
  submitted_at datetime2(3) NOT NULL DEFAULT SYSDATETIME(),
  previous_submission_id uniqueidentifier NULL REFERENCES dbo.WorkOrderRepairSubmission(submission_id),
  arrival_at_snapshot datetime2(3) NOT NULL,
  result_snapshot nvarchar(1000) NOT NULL CHECK(LEN(LTRIM(RTRIM(result_snapshot)))>0),
  parts_summary_snapshot nvarchar(300) NOT NULL,
  payload_hash char(64) NOT NULL,
  CONSTRAINT CK_WorkOrderRepairSubmission_previous CHECK(previous_submission_id IS NULL OR previous_submission_id<>submission_id)
 );
 CREATE INDEX IX_WorkOrderRepairSubmission_order ON dbo.WorkOrderRepairSubmission(work_order_id,submitted_at,submission_id);
 CREATE UNIQUE INDEX UX_WorkOrderRepairSubmission_successor ON dbo.WorkOrderRepairSubmission(previous_submission_id)
 WHERE previous_submission_id IS NOT NULL;
 CREATE TABLE dbo.WorkOrderPartItem(
  submission_id uniqueidentifier NOT NULL REFERENCES dbo.WorkOrderRepairSubmission(submission_id),
  line_number int NOT NULL CHECK(line_number>0),
  part_name nvarchar(80) NOT NULL CHECK(LEN(LTRIM(RTRIM(part_name)))>0),
  specification nvarchar(120) NOT NULL CHECK(LEN(LTRIM(RTRIM(specification)))>0),
  quantity int NOT NULL CHECK(quantity>0),
  replacement_reason nvarchar(300) NOT NULL CHECK(LEN(LTRIM(RTRIM(replacement_reason)))>0),
  replaced_at datetime2(3) NOT NULL,
  CONSTRAINT PK_WorkOrderPartItem PRIMARY KEY(submission_id,line_number)
 );
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_WorkOrderRepairSubmission_immutable ON dbo.WorkOrderRepairSubmission
 INSTEAD OF UPDATE,DELETE AS BEGIN SET NOCOUNT ON; THROW 52993,''Repair submission history is immutable.'',1; END;';
 EXEC sys.sp_executesql N'CREATE TRIGGER dbo.tr_WorkOrderPartItem_immutable ON dbo.WorkOrderPartItem
 INSTEAD OF UPDATE,DELETE AS BEGIN SET NOCOUNT ON; THROW 52994,''Submitted parts history is immutable.'',1; END;';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
