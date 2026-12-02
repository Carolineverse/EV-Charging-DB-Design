-- Read-only personal coupon wallet, no claim/issue/payment permission.
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52990,'Approve personal coupon viewing first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52991,'EV_WEB_TEST only.',1;
IF EXISTS(SELECT 1 FROM dbo.SysPermission WHERE permission_code='COUPON_VIEW_SELF')
 THROW 52992,'Permission exists; inspect before repeating.',1;
IF NOT EXISTS(SELECT 1 FROM dbo.SysRole WHERE role_code='R04' AND status=1)
 THROW 52993,'Active R04 role required.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 INSERT dbo.SysPermission(permission_code,permission_name,module_code,action_code,description,status)
 VALUES('COUPON_VIEW_SELF',N'查看本人优惠券','A2','VIEW_SELF',N'仅查看本人券、适用范围及本人核销记录；不含领券、发券或代操作',1);
 INSERT dbo.RolePermission(role_id,permission_id,data_scope,status)
 SELECT r.role_id,p.permission_id,'SELF',1 FROM dbo.SysRole r CROSS JOIN dbo.SysPermission p
 WHERE r.role_code='R04' AND p.permission_code='COUPON_VIEW_SELF';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
