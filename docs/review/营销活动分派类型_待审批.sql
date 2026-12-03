SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52994,'Approve marketing assignment type first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52995,'EV_WEB_TEST only.',1;
DECLARE @Expected nvarchar(max)=N'([case_type]=''SETTLEMENT_GENERATE'' OR [case_type]=''ENTERPRISE_BILL'' OR [case_type]=''PERSONAL_INVOICE'' OR [case_type]=''REFUND'' OR [case_type]=''ORDER_EXCEPTION'')';
IF NOT EXISTS(SELECT 1 FROM sys.check_constraints WHERE parent_object_id=OBJECT_ID('dbo.ServiceCaseAssignment')
 AND name='CK_ServiceCaseAssignment_type' AND definition COLLATE Latin1_General_100_BIN2=@Expected COLLATE Latin1_General_100_BIN2
 AND is_disabled=0 AND is_not_trusted=0)
 THROW 52996,'Assignment constraint differs; inspect before changing.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 ALTER TABLE dbo.ServiceCaseAssignment DROP CONSTRAINT CK_ServiceCaseAssignment_type;
 ALTER TABLE dbo.ServiceCaseAssignment WITH CHECK ADD CONSTRAINT CK_ServiceCaseAssignment_type
  CHECK(case_type IN ('ORDER_EXCEPTION','REFUND','PERSONAL_INVOICE','ENTERPRISE_BILL','SETTLEMENT_GENERATE','PROMOTION'));
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
