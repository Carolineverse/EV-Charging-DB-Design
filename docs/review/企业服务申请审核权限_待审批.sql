/* REVIEW ONLY. New independent R01 service application review permission.
   Does not authorize tariff activation, credit approval or receipt confirmation. */
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52930,'Review-only: service application review grant is not approved.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52931,'EV_WEB_TEST only.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 IF EXISTS(SELECT 1 FROM dbo.SysPermission WHERE permission_code='ENTERPRISE_SERVICE_REVIEW')
  THROW 52932,'Permission already exists; inspect current grants.',1;
 IF NOT EXISTS(SELECT 1 FROM dbo.SysRole WHERE role_code='R01' AND status=1)
  THROW 52933,'Enabled R01 role is required.',1;
 IF COALESCE(COLUMNPROPERTY(OBJECT_ID('dbo.SysPermission'),'permission_id','IsIdentity'),0)<>1
  THROW 52934,'Permission IDs must be database generated.',1;
 INSERT dbo.SysPermission(permission_code,permission_name,module_code,action_code,description)
 VALUES('ENTERPRISE_SERVICE_REVIEW',N'审核企业服务申请','A2','SERVICE_APPLY_REVIEW',N'审核企业对公月结及专属价格申请，记录结论；不自动激活费率或授信');
 INSERT dbo.RolePermission(role_id,permission_id,data_scope,status)
 SELECT r.role_id,p.permission_id,'ALL',1 FROM dbo.SysRole r CROSS JOIN dbo.SysPermission p
 WHERE r.role_code='R01' AND p.permission_code='ENTERPRISE_SERVICE_REVIEW';
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
