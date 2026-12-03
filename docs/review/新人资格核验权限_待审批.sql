SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52997,'Approve newcomer verification first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52998,'EV_WEB_TEST only.',1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF EXISTS (SELECT 1 FROM dbo.SysPermission WITH (UPDLOCK,HOLDLOCK) WHERE permission_code='NEWCOMER_VERIFY')
        THROW 52999,'Permission already exists.',1;
    IF NOT EXISTS (SELECT 1 FROM dbo.SysRole WHERE role_code='R01' AND status=1)
        THROW 52993,'Active R01 role required.',1;
    INSERT dbo.SysPermission(permission_code,permission_name,module_code,action_code,description,status)
    VALUES('NEWCOMER_VERIFY',N'新人资格核验','A2','VERIFY',N'人工核验新人券的测试身份和车辆材料',1);
    INSERT dbo.RolePermission(role_id,permission_id,data_scope,status)
    SELECT r.role_id,p.permission_id,'ALL',1 FROM dbo.SysRole r CROSS JOIN dbo.SysPermission p
    WHERE r.role_code='R01' AND p.permission_code='NEWCOMER_VERIFY';
    COMMIT;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK;
    THROW;
END CATCH;
