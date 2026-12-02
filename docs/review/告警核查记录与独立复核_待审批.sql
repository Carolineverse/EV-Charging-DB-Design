/* Disabled review copy retained after explicit user execution approval.
   Applied to EV_WEB_TEST on 2026-12-02 after a complete rollback rehearsal.
   Original rows preserved; new objects/grant verified. Do not execute again.
   Target: EV_WEB_TEST. Not included in install_all.sql or start-web.ps1.
   No historic alarm/feedback/device row is updated by this script.
   The APIs described below are NOT enabled by creating these tables.
*/
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET ARITHABORT ON;
SET NUMERIC_ROUNDABORT OFF;
SET XACT_ABORT ON;
SET NOCOUNT ON;

DECLARE @ExecuteApprovedMigration bit = 0;
IF @ExecuteApprovedMigration <> 1
    THROW 53500, 'Review only: execution and new grants have NOT been approved.', 1;
IF DB_NAME() <> 'EV_WEB_TEST'
    THROW 53501, 'This proposal targets the independent EV_WEB_TEST database only.', 1;
IF OBJECT_ID('dbo.AlarmVerification', 'U') IS NOT NULL
    OR OBJECT_ID('dbo.AlarmVerificationReview', 'U') IS NOT NULL
    THROW 53502, 'Proposed table already exists; inspect it instead of overwriting.', 1;
IF EXISTS(SELECT 1 FROM dbo.SysPermission WHERE permission_code='ALARM_VERIFICATION_REVIEW')
    THROW 53503, 'Proposed permission already exists; inspect its grants before proceeding.', 1;
IF NOT EXISTS(SELECT 1 FROM dbo.SysRole WHERE role_code='R01' AND status=1)
    THROW 53504, 'An active R01 role is required.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    CREATE TABLE dbo.AlarmVerification (
        verification_id BIGINT IDENTITY(1,1) NOT NULL,
        alarm_id BIGINT NOT NULL,
        checker_staff_id VARCHAR(20) NOT NULL,
        checker_account_id BIGINT NOT NULL,
        checked_at DATETIME2(3) NOT NULL,
        conclusion VARCHAR(20) NOT NULL,
        inspection_evidence NVARCHAR(1000) NOT NULL,
        function_test_evidence NVARCHAR(1000) NULL,
        alarm_snapshot_hash CHAR(64) NOT NULL,
        request_id UNIQUEIDENTIFIER NOT NULL,
        created_at DATETIME2(3) NOT NULL CONSTRAINT DF_AlarmVerification_created DEFAULT SYSDATETIME(),
        CONSTRAINT PK_AlarmVerification PRIMARY KEY(verification_id),
        CONSTRAINT UQ_AlarmVerification_request UNIQUE(request_id),
        CONSTRAINT FK_AlarmVerification_alarm FOREIGN KEY(alarm_id) REFERENCES dbo.Alarm(alarm_id),
        CONSTRAINT FK_AlarmVerification_staff FOREIGN KEY(checker_staff_id) REFERENCES dbo.StaffProfile(staff_id),
        CONSTRAINT FK_AlarmVerification_account FOREIGN KEY(checker_account_id) REFERENCES dbo.SysAccount(account_id),
        CONSTRAINT CK_AlarmVerification_conclusion CHECK(conclusion IN ('CONFIRMED_FAULT','NO_FAULT','INSUFFICIENT')),
        CONSTRAINT CK_AlarmVerification_evidence CHECK(LEN(LTRIM(RTRIM(inspection_evidence)))>0),
        CONSTRAINT CK_AlarmVerification_no_fault_test CHECK(conclusion<>'NO_FAULT' OR
            (function_test_evidence IS NOT NULL AND LEN(LTRIM(RTRIM(function_test_evidence)))>0)),
        CONSTRAINT CK_AlarmVerification_time CHECK(checked_at<=created_at),
        CONSTRAINT CK_AlarmVerification_hash CHECK(LEN(alarm_snapshot_hash)=64 AND
            alarm_snapshot_hash COLLATE Latin1_General_100_BIN2 NOT LIKE '%[^0-9a-f]%')
    );
    CREATE INDEX IX_AlarmVerification_alarm ON dbo.AlarmVerification(alarm_id,verification_id DESC);

    CREATE TABLE dbo.AlarmVerificationReview (
        verification_review_id BIGINT IDENTITY(1,1) NOT NULL,
        verification_id BIGINT NOT NULL,
        reviewer_account_id BIGINT NOT NULL,
        decision VARCHAR(20) NOT NULL,
        review_opinion NVARCHAR(1000) NOT NULL,
        reviewed_at DATETIME2(3) NOT NULL CONSTRAINT DF_AlarmVerificationReview_time DEFAULT SYSDATETIME(),
        closure_confirmed_at DATETIME2(3) NULL,
        request_id UNIQUEIDENTIFIER NOT NULL,
        CONSTRAINT PK_AlarmVerificationReview PRIMARY KEY(verification_review_id),
        CONSTRAINT UQ_AlarmVerificationReview_request UNIQUE(request_id),
        CONSTRAINT UQ_AlarmVerificationReview_version UNIQUE(verification_id),
        CONSTRAINT FK_AlarmVerificationReview_verification FOREIGN KEY(verification_id) REFERENCES dbo.AlarmVerification(verification_id),
        CONSTRAINT FK_AlarmVerificationReview_account FOREIGN KEY(reviewer_account_id) REFERENCES dbo.SysAccount(account_id),
        CONSTRAINT CK_AlarmVerificationReview_decision CHECK(decision IN ('APPROVED','RETURNED')),
        CONSTRAINT CK_AlarmVerificationReview_opinion CHECK(LEN(LTRIM(RTRIM(review_opinion)))>0),
        CONSTRAINT CK_AlarmVerificationReview_closure CHECK(
            (decision='APPROVED' AND closure_confirmed_at IS NOT NULL AND closure_confirmed_at=reviewed_at)
            OR (decision='RETURNED' AND closure_confirmed_at IS NULL))
    );

    -- SysPermission.permission_id is IDENTITY in the verified live schema.
    INSERT dbo.SysPermission(permission_code,permission_name,module_code,action_code,description)
    VALUES('ALARM_VERIFICATION_REVIEW',N'告警核查复核','C','REVIEW',
        N'独立复核未发现故障的核查记录；禁止检查人自审；不等同维修工单复核。');
    INSERT dbo.RolePermission(role_id,permission_id,data_scope)
    SELECT r.role_id,p.permission_id,'ALL' FROM dbo.SysRole r CROSS JOIN dbo.SysPermission p
    WHERE r.role_code='R01' AND r.status=1 AND p.permission_code='ALARM_VERIFICATION_REVIEW';

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;

/* Implementation obligations after separate execution approval:
   - R02 ALARM_HANDLE/ASSIGNED + active employment and current station assignment;
     checker_staff_id/account_id must both match the authenticated employee.
   - New verification rows are append-only through application APIs. Returned
     material requires a new verification_id, never overwriting old evidence.
     Table creation does not itself prevent privileged direct SQL edits.
   - Only current PENDING_VERIFY alarms, valid dictionary target and chronology
     may be verified. CONFIRMED_FAULT goes to the existing dispatch workflow;
     INSUFFICIENT remains pending verification, with no recovery assertion.
   - Only NO_FAULT may be submitted for independent R01 review. Current
     ALARM_VERIFICATION_REVIEW/ALL, active staff, non-self-review, latest
     verification, unchanged alarm snapshot, no active repair conflict and
     checked_at<=reviewed_at must be checked while holding transaction locks.
   - APPROVED inserts review with a single server timestamp for reviewed_at and
     closure_confirmed_at; transitions ONLY this alarm to CLOSED_UNCONFIRMED;
     recovered_at stays NULL. RETURNED does not close the alarm.
   - Review and audit/status transition must be atomic, idempotent and mutually
     exclusive. Never backfill old CLOSED_UNCONFIRMED alarms automatically.
   - Device availability stays with the existing status authority. No automatic
     IDLE or broader access follows from this review or a final feedback reply.
   - R03 manual alarm registration reuses ALARM_CREATE_MANUAL/ASSIGNED and
     current station access, checks duplicates and matches dictionary target;
     manual creation/verification must not bypass new-order blocking rules.
   - Add feedback closure proof for CLOSED_UNCONFIRMED only after these APIs
     and their rollback tests pass. Creating these tables alone is insufficient.
*/
