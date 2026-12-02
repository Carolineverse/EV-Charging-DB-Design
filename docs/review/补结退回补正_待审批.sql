-- 2026-12-03: approved workflow; concrete schema amendment awaiting approval.
-- This file does not execute unless its explicit switch is enabled.
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52970,'Review and approve the supplement return amendment first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52971,'EV_WEB_TEST only.',1;
IF OBJECT_ID('dbo.SettlementSupplement','U') IS NULL OR COL_LENGTH('dbo.SettlementSupplement','previous_supplement_id') IS NOT NULL
 THROW 52972,'Unexpected supplement schema; inspect before applying.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 ALTER TABLE dbo.SettlementSupplement ADD
  previous_supplement_id uniqueidentifier NULL,
  submission_number int NOT NULL CONSTRAINT DF_SettlementSupplement_submission DEFAULT 1 WITH VALUES,
  returned_by bigint NULL,
  returned_at datetime2(3) NULL,
  return_reason nvarchar(500) NULL;
 EXEC sys.sp_executesql N'ALTER TABLE dbo.SettlementSupplement ADD
  CONSTRAINT FK_SettlementSupplement_previous FOREIGN KEY(previous_supplement_id) REFERENCES dbo.SettlementSupplement(supplement_id),
  CONSTRAINT FK_SettlementSupplement_returner FOREIGN KEY(returned_by) REFERENCES dbo.SysAccount(account_id),
  CONSTRAINT CK_SettlementSupplement_submission CHECK(
   (previous_supplement_id IS NULL AND submission_number=1) OR
   (previous_supplement_id IS NOT NULL AND previous_supplement_id<>supplement_id AND submission_number>1));';
 DECLARE @statusCheck sysname;
 SELECT @statusCheck=name FROM sys.check_constraints
 WHERE parent_object_id=OBJECT_ID('dbo.SettlementSupplement') AND parent_column_id=COLUMNPROPERTY(OBJECT_ID('dbo.SettlementSupplement'),'status','ColumnId');
 IF @statusCheck IS NULL THROW 52973,'Expected status constraint missing.',1;
 DECLARE @dropStatus nvarchar(max)=N'ALTER TABLE dbo.SettlementSupplement DROP CONSTRAINT '+QUOTENAME(@statusCheck);
 EXEC sys.sp_executesql @dropStatus;
 ALTER TABLE dbo.SettlementSupplement DROP CONSTRAINT CK_SettlementSupplement_review;
 EXEC sys.sp_executesql N'ALTER TABLE dbo.SettlementSupplement ADD
  CONSTRAINT CK_SettlementSupplement_status CHECK(status IN (''PENDING'',''APPROVED'',''REJECTED'',''APPLIED'',''RETURNED'')),
  CONSTRAINT CK_SettlementSupplement_review CHECK(
   (status IN (''PENDING'',''RETURNED'') AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_opinion IS NULL AND review_evidence IS NULL) OR
   (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by<>created_by
    AND NULLIF(LTRIM(RTRIM(review_opinion)),N'''') IS NOT NULL AND NULLIF(LTRIM(RTRIM(review_evidence)),N'''') IS NOT NULL)),
  CONSTRAINT CK_SettlementSupplement_return CHECK(
   (status=''RETURNED'' AND returned_by IS NOT NULL AND returned_by<>created_by AND returned_at IS NOT NULL
    AND NULLIF(LTRIM(RTRIM(return_reason)),N'''') IS NOT NULL) OR
   (status<>''RETURNED'' AND returned_by IS NULL AND returned_at IS NULL AND return_reason IS NULL));';
 DROP INDEX UX_SettlementSupplement_active_order ON dbo.SettlementSupplement;
 CREATE UNIQUE INDEX UX_SettlementSupplement_active_order ON dbo.SettlementSupplement(order_id)
 WHERE status<>'REJECTED' AND status<>'RETURNED';
 EXEC sys.sp_executesql N'CREATE UNIQUE INDEX UX_SettlementSupplement_single_successor ON dbo.SettlementSupplement(previous_supplement_id)
 WHERE previous_supplement_id IS NOT NULL;';
 EXEC sys.sp_executesql N'CREATE OR ALTER TRIGGER dbo.tr_SettlementSupplement_AppliedImmutable ON dbo.SettlementSupplement
 AFTER INSERT,UPDATE AS BEGIN SET NOCOUNT ON;
 IF EXISTS(SELECT 1 FROM deleted WHERE status IN (''APPLIED'',''REJECTED'',''RETURNED''))
 THROW 52965,''Final submission history is immutable.'',1;
 IF EXISTS(SELECT 1 FROM inserted i LEFT JOIN deleted d ON i.supplement_id=d.supplement_id
 WHERE d.supplement_id IS NULL AND i.status<>''PENDING'')
 THROW 52974,''New submissions must start pending review.'',1;
 IF EXISTS(SELECT 1 FROM inserted i LEFT JOIN dbo.SettlementSupplement p ON p.supplement_id=i.previous_supplement_id
 WHERE i.previous_supplement_id IS NOT NULL AND (p.supplement_id IS NULL OR p.status<>''RETURNED''
 OR p.order_id<>i.order_id OR p.review_case_id<>i.review_case_id OR p.original_settlement_id<>i.original_settlement_id
 OR p.source_period_month<>i.source_period_month OR i.submission_number<>p.submission_number+1))
 THROW 52975,''Resubmission must follow the returned submission of the same case.'',1;
 IF EXISTS(SELECT 1 FROM inserted i JOIN deleted d ON i.supplement_id=d.supplement_id WHERE
 i.order_id<>d.order_id OR i.review_case_id<>d.review_case_id OR i.original_settlement_id<>d.original_settlement_id
 OR i.source_period_month<>d.source_period_month OR i.source_gross_amount<>d.source_gross_amount
 OR i.source_platform_fee<>d.source_platform_fee OR i.source_platform_rate<>d.source_platform_rate
 OR i.supplement_amount<>d.supplement_amount OR i.source_snapshot<>d.source_snapshot OR i.created_by<>d.created_by
 OR i.created_at<>d.created_at OR i.request_id<>d.request_id OR i.submission_number<>d.submission_number
 OR EXISTS(SELECT i.previous_supplement_id EXCEPT SELECT d.previous_supplement_id)
 OR NOT ((d.status=''PENDING'' AND i.status IN (''APPROVED'',''REJECTED'',''RETURNED''))
 OR (d.status=''APPROVED'' AND i.status IN (''APPLIED'',''RETURNED''))))
 THROW 52966,''Submission source is immutable; invalid transition.'',1;
 IF EXISTS(SELECT 1 FROM inserted i JOIN deleted d ON i.supplement_id=d.supplement_id
 WHERE NOT(d.status=''PENDING'' AND i.status IN (''APPROVED'',''REJECTED''))
 AND EXISTS(SELECT i.reviewed_by,i.reviewed_at,i.review_opinion,i.review_evidence
 EXCEPT SELECT d.reviewed_by,d.reviewed_at,d.review_opinion,d.review_evidence))
 THROW 52976,''Prior review evidence must be preserved.'',1;
 IF EXISTS(SELECT 1 FROM inserted i LEFT JOIN dbo.SettlementDetail x
 ON x.order_id=i.order_id AND x.settlement_id=i.target_settlement_id WHERE i.status=''APPLIED'' AND x.detail_id IS NULL)
 THROW 52967,''Applied supplements require their receiving detail.'',1;
 END;';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
