/* SUPERSEDED 2026-12-01: do not execute this V1 draft; review 企业付款申报与收款核验_V2_待审批.sql instead. */
/* REVIEW ONLY. No migration approval. Not included in install scripts. */
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52920,'Review-only payment submission draft; execution is not approved.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52921,'EV_WEB_TEST only.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 IF OBJECT_ID('dbo.EnterprisePaymentSubmission','U') IS NOT NULL
  THROW 52922,'Submission table already exists. Inspect before applying.',1;
 CREATE TABLE dbo.EnterprisePaymentSubmission(
  submission_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
  request_id UNIQUEIDENTIFIER NOT NULL UNIQUE,
  enterprise_settlement_id VARCHAR(20) NOT NULL,
  submitted_by_account_id BIGINT NOT NULL,
  payment_reference NVARCHAR(100) NOT NULL,
  payment_date DATE NOT NULL,
  remarks NVARCHAR(500) NULL,
  bill_amount_snapshot DECIMAL(12,2) NOT NULL,
  submitted_at DATETIME2(3) NOT NULL DEFAULT SYSDATETIME(),
  CONSTRAINT FK_EnterprisePaymentSubmission_bill FOREIGN KEY(enterprise_settlement_id) REFERENCES dbo.EnterpriseSettlement(enterprise_settlement_id),
  CONSTRAINT FK_EnterprisePaymentSubmission_actor FOREIGN KEY(submitted_by_account_id) REFERENCES dbo.SysAccount(account_id),
  CONSTRAINT CK_EnterprisePaymentSubmission_reference CHECK(LEN(LTRIM(RTRIM(payment_reference)))>0),
  CONSTRAINT CK_EnterprisePaymentSubmission_amount CHECK(bill_amount_snapshot>=0)
 );
 CREATE INDEX IX_EnterprisePaymentSubmission_bill ON dbo.EnterprisePaymentSubmission(enterprise_settlement_id,submission_id DESC);
 -- Do not add grants, change old payment constraints, or mark any bill paid.
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
