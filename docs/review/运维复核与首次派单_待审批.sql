/* REVIEW ONLY. Not included in install_all.sql. No migration has been executed.
   Target: approved independent EV_WEB_TEST only. Change the guard only after
   explicit approval of this exact script and execution time. */
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit = 0;
IF @ExecuteApprovedMigration <> 1 THROW 52800, 'Review-only migration: execution has not been approved.', 1;
IF DB_NAME() <> 'EV_WEB_TEST' THROW 52801, 'This draft targets EV_WEB_TEST only.', 1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID('dbo.WorkOrderReview','U') IS NOT NULL
        THROW 52802, 'Review table already exists. Inspect existing schema before proceeding.', 1;
    IF EXISTS(SELECT 1 FROM dbo.SysPermission WHERE permission_code IN ('WORKORDER_REVIEW','WORKORDER_DISPATCH'))
        THROW 52803, 'Proposed permission already exists. Inspect existing grants before proceeding.', 1;
    IF NOT EXISTS(SELECT 1 FROM dbo.SysRole WHERE role_code='R01' AND status=1)
        THROW 52804, 'Enabled R01 role is required.', 1;

    CREATE TABLE dbo.WorkOrderReview (
        review_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        work_order_id BIGINT NOT NULL,
        request_id UNIQUEIDENTIFIER NOT NULL UNIQUE,
        reviewer_account_id BIGINT NOT NULL,
        reviewed_at DATETIME2(3) NOT NULL DEFAULT SYSDATETIME(),
        decision VARCHAR(20) NOT NULL,
        review_evidence NVARCHAR(1000) NOT NULL,
        device_recovery_evidence NVARCHAR(1000) NULL,
        CONSTRAINT FK_WorkOrderReview_order FOREIGN KEY(work_order_id) REFERENCES dbo.WorkOrder(work_order_id),
        CONSTRAINT FK_WorkOrderReview_actor FOREIGN KEY(reviewer_account_id) REFERENCES dbo.SysAccount(account_id),
        CONSTRAINT CK_WorkOrderReview_decision CHECK(decision IN ('APPROVED','RETURNED')),
        CONSTRAINT CK_WorkOrderReview_evidence CHECK(LEN(LTRIM(RTRIM(review_evidence)))>0),
        CONSTRAINT CK_WorkOrderReview_recovery CHECK(decision<>'APPROVED' OR
            (device_recovery_evidence IS NOT NULL AND LEN(LTRIM(RTRIM(device_recovery_evidence)))>0))
    );
    CREATE INDEX IX_WorkOrderReview_order_time ON dbo.WorkOrderReview(work_order_id,reviewed_at);

    DECLARE @next BIGINT;
    SELECT @next=COALESCE(MAX(permission_id),0)+1 FROM dbo.SysPermission WITH (UPDLOCK,HOLDLOCK);
    INSERT dbo.SysPermission(permission_id,permission_code,permission_name,module_code,action_code,description)
    VALUES(@next,'WORKORDER_REVIEW',N'复核维修工单','C','REVIEW',N'R01复核维修结果；禁止维修提交人自审；通过须有恢复证据。'),
          (@next+1,'WORKORDER_DISPATCH',N'首次派发维修工单','C','DISPATCH',N'只派给在岗、可接单且有该场站有效分配的工程师。');
    INSERT dbo.RolePermission(role_id,permission_id,data_scope)
    SELECT role_id,@next,'ALL' FROM dbo.SysRole WHERE role_code='R01';
    INSERT dbo.RolePermission(role_id,permission_id,data_scope)
    SELECT role_id,@next+1,'ALL' FROM dbo.SysRole WHERE role_code='R01';
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
/* Subsequent API implementation must recheck live grants, lock alarm/workorder,
   reject self-review using the recorded repair actor, and atomically append review,
   transition workorder/alarm, update eligible device state/history and audit.
   Unresolved blocking alarms, offline telemetry or active charging prevent IDLE.
   First dispatch must serialize on alarm and recheck duty and station assignment.
   This draft does not change procedures, historic rows or default seed counts. */
