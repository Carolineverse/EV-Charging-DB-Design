-- 提案已撤回：用户2026-12-03批准普通活动由客服定向发券，不新增普通活动自领权限。
-- 不属于已批准实施脚本；保留原提案供追溯，禁止在本轮执行。
SET XACT_ABORT ON;
DECLARE @ExecuteApprovedMigration bit=0;
IF @ExecuteApprovedMigration<>1 THROW 52997,'Approve personal coupon claiming first.',1;
IF DB_NAME()<>'EV_WEB_TEST' THROW 52998,'EV_WEB_TEST only.',1;
IF EXISTS(SELECT 1 FROM dbo.SysPermission WHERE permission_code='COUPON_CLAIM_SELF')
 THROW 52999,'Claim permission exists; inspect before repeating.',1;
IF NOT EXISTS(SELECT 1 FROM dbo.SysRole WHERE role_code='R04' AND status=1)
 THROW 52993,'Active R04 role required.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 INSERT dbo.SysPermission(permission_code,permission_name,module_code,action_code,description,status)
 VALUES('COUPON_CLAIM_SELF',N'领取本人优惠券','A2','CLAIM_SELF',N'本人按新活动规则领取；不包含给他人发券、核销或改余额',1);
 INSERT dbo.RolePermission(role_id,permission_id,data_scope,status)
 SELECT r.role_id,p.permission_id,'SELF',1 FROM dbo.SysRole r CROSS JOIN dbo.SysPermission p
 WHERE r.role_code='R04' AND p.permission_code='COUPON_CLAIM_SELF';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
