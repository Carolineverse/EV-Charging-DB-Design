/* REVIEW V2 ONLY. Supersedes the unexecuted single-table draft.
   No execution approval. Requires sqlcmd -I (and the SET options below).
   Adds two append-only tables, their indexes/triggers, and one R01 permission.
   Does not update old bills, memberships, grants or payment state. */
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET QUOTED_IDENTIFIER ON;
SET NUMERIC_ROUNDABORT OFF;
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52940,'Payment V2 is review-only; execution is not approved.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52941,'EV_WEB_TEST only.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 IF OBJECT_ID('dbo.EnterprisePaymentSubmission','U') IS NOT NULL OR OBJECT_ID('dbo.EnterprisePaymentReview','U') IS NOT NULL
  THROW 52942,'Payment objects already exist; inspect before proceeding.',1;
 IF EXISTS(SELECT 1 FROM dbo.SysPermission WHERE permission_code='ENTERPRISE_RECEIPT_REVIEW')
  THROW 52943,'Receipt review permission already exists; inspect grants.',1;
 IF COALESCE(COLUMNPROPERTY(OBJECT_ID('dbo.SysPermission'),'permission_id','IsIdentity'),0)<>1
  THROW 52944,'Permission IDs must be database generated.',1;
 IF NOT EXISTS(SELECT 1 FROM dbo.SysRole WHERE role_code='R01' AND status=1)
  THROW 52945,'Enabled R01 role required.',1;
 CREATE TABLE dbo.EnterprisePaymentSubmission(
  submission_id BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_EnterprisePaymentSubmission PRIMARY KEY,
  request_id UNIQUEIDENTIFIER NOT NULL CONSTRAINT UQ_EnterprisePaymentSubmission_request UNIQUE,
  enterprise_settlement_id VARCHAR(20) NOT NULL,
  submitted_by_account_id BIGINT NOT NULL,
  payer_name NVARCHAR(100) NOT NULL,
  payment_amount DECIMAL(12,2) NOT NULL,
  payment_date DATE NOT NULL,
  payment_reference NVARCHAR(100) NOT NULL,
  remarks NVARCHAR(500) NULL,
  bill_amount_snapshot DECIMAL(12,2) NOT NULL,
  replaces_submission_id BIGINT NULL,
  submitted_at DATETIME2(3) NOT NULL CONSTRAINT DF_EnterprisePaymentSubmission_created DEFAULT SYSDATETIME(),
  CONSTRAINT FK_EnterprisePaymentSubmission_bill FOREIGN KEY(enterprise_settlement_id) REFERENCES dbo.EnterpriseSettlement(enterprise_settlement_id),
  CONSTRAINT FK_EnterprisePaymentSubmission_actor FOREIGN KEY(submitted_by_account_id) REFERENCES dbo.SysAccount(account_id),
  CONSTRAINT FK_EnterprisePaymentSubmission_previous FOREIGN KEY(replaces_submission_id) REFERENCES dbo.EnterprisePaymentSubmission(submission_id),
  CONSTRAINT CK_EnterprisePaymentSubmission_amounts CHECK(payment_amount>0 AND bill_amount_snapshot>0),
  CONSTRAINT CK_EnterprisePaymentSubmission_text CHECK(LEN(LTRIM(RTRIM(payer_name)))>0 AND LEN(LTRIM(RTRIM(payment_reference)))>0),
  CONSTRAINT CK_EnterprisePaymentSubmission_previous CHECK(replaces_submission_id IS NULL OR replaces_submission_id<>submission_id)
 );
 CREATE INDEX IX_EnterprisePaymentSubmission_bill ON dbo.EnterprisePaymentSubmission(enterprise_settlement_id,submission_id DESC);
 CREATE UNIQUE INDEX UX_EnterprisePaymentSubmission_previous ON dbo.EnterprisePaymentSubmission(replaces_submission_id) WHERE replaces_submission_id IS NOT NULL;
 CREATE TABLE dbo.EnterprisePaymentReview(
  payment_review_id BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_EnterprisePaymentReview PRIMARY KEY,
  request_id UNIQUEIDENTIFIER NOT NULL CONSTRAINT UQ_EnterprisePaymentReview_request UNIQUE,
  submission_id BIGINT NOT NULL CONSTRAINT UQ_EnterprisePaymentReview_submission UNIQUE,
  decision VARCHAR(20) NOT NULL,
  reviewed_by_account_id BIGINT NOT NULL,
  reviewed_at DATETIME2(3) NOT NULL CONSTRAINT DF_EnterprisePaymentReview_created DEFAULT SYSDATETIME(),
  opinion NVARCHAR(1000) NOT NULL,
  received_amount DECIMAL(12,2) NULL,
  received_date DATE NULL,
  receiving_account_code VARCHAR(50) NULL,
  bank_transaction_no NVARCHAR(100) NULL,
  bank_identity_hash CHAR(64) NULL,
  CONSTRAINT FK_EnterprisePaymentReview_submission FOREIGN KEY(submission_id) REFERENCES dbo.EnterprisePaymentSubmission(submission_id),
  CONSTRAINT FK_EnterprisePaymentReview_actor FOREIGN KEY(reviewed_by_account_id) REFERENCES dbo.SysAccount(account_id),
  CONSTRAINT CK_EnterprisePaymentReview_decision CHECK(decision IN ('MATCHED','RETURNED')),
  CONSTRAINT CK_EnterprisePaymentReview_opinion CHECK(LEN(LTRIM(RTRIM(opinion)))>0),
  CONSTRAINT CK_EnterprisePaymentReview_fields CHECK(
   (decision='MATCHED' AND received_amount IS NOT NULL AND received_amount>0 AND received_date IS NOT NULL
    AND receiving_account_code IS NOT NULL AND LEN(LTRIM(RTRIM(receiving_account_code)))>0
    AND bank_transaction_no IS NOT NULL AND LEN(LTRIM(RTRIM(bank_transaction_no)))>0 AND bank_identity_hash IS NOT NULL)
   OR (decision='RETURNED' AND received_amount IS NULL AND received_date IS NULL
    AND receiving_account_code IS NULL AND bank_transaction_no IS NULL AND bank_identity_hash IS NULL)),
  CONSTRAINT CK_EnterprisePaymentReview_hash CHECK(bank_identity_hash IS NULL OR
   (LEN(bank_identity_hash)=64 AND bank_identity_hash COLLATE Latin1_General_100_BIN2 NOT LIKE '%[^0-9a-f]%'))
 );
 CREATE UNIQUE INDEX UX_EnterprisePaymentReview_bank ON dbo.EnterprisePaymentReview(bank_identity_hash) WHERE bank_identity_hash IS NOT NULL;
 EXEC(N'CREATE TRIGGER dbo.tr_EnterprisePaymentSubmission_immutable ON dbo.EnterprisePaymentSubmission INSTEAD OF UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 52946, ''Payment submissions are append-only.'', 1; END');
 EXEC(N'CREATE TRIGGER dbo.tr_EnterprisePaymentReview_immutable ON dbo.EnterprisePaymentReview INSTEAD OF UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 52947, ''Payment reviews are append-only.'', 1; END');
 INSERT dbo.SysPermission(permission_code,permission_name,module_code,action_code,description)
 VALUES('ENTERPRISE_RECEIPT_REVIEW',N'核验企业账单收款','A2','RECEIPT_REVIEW',N'核验银行流水并登记账单收款匹配结果；不得发起银行转账或退款');
 INSERT dbo.RolePermission(role_id,permission_id,data_scope,status)
 SELECT r.role_id,p.permission_id,'ALL',1 FROM dbo.SysRole r CROSS JOIN dbo.SysPermission p
 WHERE r.role_code='R01' AND p.permission_code='ENTERPRISE_RECEIPT_REVIEW';
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
