# Web 阶段验收与运行说明

本文件记录首轮只读交付。当前工程的界面、已批准范围与新增写操作见 [本轮开发与界面方案](本轮开发与界面方案.md)，实际验收使用 EV_WEB_TEST。

## 基线与隔离

GitHub `integration` 与本地 `integration` 均指向 `4474946f6c85e3f365c4dd811e8d410dcae1db37`。该提交包含 SQL Server schema、seed、views、routines、Python 持久层和数据库测试。桌面副本的 `feat/web-rbac-foundation` 从同一提交起步，FastAPI 应用、Vue 工程及其测试位于未提交工作区。本次将这些代码带入独立仓库的 `feat/web-rbac-acceptance-a1-a2`。

`sql/seed/r_base.sql` 定义 70 项权限和默认 84 条角色授权，R01–R05 分别是 24、12、21、15、12 条。字典中的 `SENSITIVE_EXPORT` 按需单独授权，默认矩阵不授予。验收读取五个演示账号的实际有效权限，并逐项比较权限代码及数据范围。

## 第一、二阶段

- 登录复用 `evplatform.auth.login`，成功后签发 30 分钟固定有效期令牌。每次受保护请求重新加载有效账号、角色及授权，验证角色与门户身份一致。前端收到当前令牌的 401 后清空 Pinia 状态和本地令牌并返回登录页。
- 员工、个人、企业门户路径分别是 `/staff`、`/personal`、`/enterprise`。动态菜单保留五角色分工，深链接也检查门户和菜单授权。工作区可显示当前账号的权限概况，授权撤销后可退回工作区。
- 菜单中的操作授权是可追溯的权限映射。只有实际接通的查询进入业务页面，其余入口显示待开发状态。角色工作台已接入导航和真实权限概况，运营 KPI、工单待办和分析图表仍待接入。

## 已联调的查询

以下路径可在启动后的 `/api/docs` 查看。每条请求从令牌身份确定账号，车主与企业查询从账号关联的有效档案确定主体。

| 页面 | API | 权限与范围 | 数据来源 |
|---|---|---|---|
| 场站概览 | `GET /api/stations` | R01 `STATION_VIEW/ALL`，R04、R05 `STATION_VIEW/PUBLIC` | `ChargingStation`、`Operator`、`v_A1StationDeviceOverview` |
| 我的通知 | `GET /api/notifications` | 五角色 `NOTIFICATION_VIEW/SELF` | `NotificationLog.recipient_account_id` |
| A1 设备信息 | `GET /api/devices` | R01 `DEVICE_VIEW/ALL`，R02 `DEVICE_VIEW/ASSIGNED` | `v_A1GunPileAvailability`，R02 用有效 `StaffStationAssignment` |
| A2 钱包余额 | `GET /api/wallet` | R04 `BALANCE_VIEW/SELF` | `v_A2MemberWalletSummary` 的钱包字段 |
| A2 车队充电明细 | `GET /api/enterprise/fleet-orders` | R05 `FLEET_ORDER_VIEW/ENTERPRISE` | 复用 `list_enterprise_orders_page` |
| A2 企业月结账单 | `GET /api/enterprise/monthly-bills` | R05 `MONTHLY_BILL_VIEW/ENTERPRISE` | `EnterpriseSettlement`，以账单为分页单位 |
| B 我的充电订单 | `GET /api/orders` | R04 `ORDER_VIEW/SELF` | 复用 `list_orders_page` 并限制 `order_type = 'PERSONAL'` |
| C 待处理告警 | `GET /api/alarms` | R01 `ALARM_VIEW/ALL`，R02 `ALARM_VIEW/ASSIGNED` | `v_PendingAlarm` 和有效场站分配 |
| D 结算台账 | `GET /api/settlements` | R01 `SETTLEMENT_VIEW/ALL` | `v_SettlementLedger` |

## 运行

需要 Python 3.11+、Node.js 24（本次使用 v24.20.0）、ODBC Driver 18，以及已部署课设 schema 和 seed 的 SQL Server 测试库。使用已经配置过密码的演示账号。本次未执行装库、迁移或密码初始化脚本。

后端终端在项目根目录执行。

```powershell
Set-Location './04_SQL脚本与数据库实施'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH = "$PWD\src"
$env:EV_DB_ODBC = 'DRIVER={ODBC Driver 18 for SQL Server};SERVER=.\SQLEXPRESS;DATABASE=EV_B_TEST;Trusted_Connection=yes;TrustServerCertificate=yes'
$env:EV_AUTH_SECRET = (.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))")
.\.venv\Scripts\python.exe -m uvicorn evplatform.web.app:app --host 127.0.0.1 --port 8000
```

另一终端在项目根目录执行。

```powershell
Set-Location './frontend'
npm ci
npm run dev
```

打开 `http://127.0.0.1:5173`。登录会更新现有账号的登录状态，请只对已获准用于演示的库和账号执行。

如果本机 8000 已占用，可给 Uvicorn 指定其他端口，并在运行 Vite 前将 `EV_WEB_API_TARGET` 设为相应的本地 API 地址。可以通过 `npm run dev -- --port 5175 --strictPort` 为 Vite 指定独立端口。

## 验收结果

| 检查 | 结果 |
|---|---|
| 前端 Vitest | 9 项通过，覆盖五角色身份加载、门户直达和会话失效 |
| TypeScript 与 Vite 生产构建 | 通过 |
| Python 无数据库测试 | 30 项通过，66 项因未配置数据库被跳过 |
| `EV_B_TEST` 指定只读用例 | 8 项通过，覆盖实际授权矩阵、本人、公共、场站分配和企业范围，以及 B/C/D 查询 |
| 本机 HTTP 冒烟 | API 健康检查、前端登录页 HTML、Vite 转发至 API 均返回 200 |

只读验收使用进程内签发的测试令牌。真实用户名密码登录、业务写入端到端测试和全套 SQL 写入回归留待独立测试库。SQL Server 17 上 SQLAlchemy 输出版本识别警告，测试通过。

## 后续工作与待批准决策

1. **R03 设备及告警查询。** seed 授予 `ASSIGNED`。权限设计明确了 R02 使用有效场站分配。R03 的部分事项使用 `ServiceCaseAssignment`，其 `case_type` 约束目前没有设备或告警类型。推荐先确认 R03 应通过获派事项关联到具体设备或告警，还是使用独立的场站分配；确认后为该来源加正反例测试。
2. **R03 订单、结算台账范围。** 数据库区分订单异常分派、退款分派和结算生成分派。推荐分别确认普通订单查询可用的事项类型，以及结算台账是否仅依据结算单的获派账号，或还需涵盖场站与账期分派。当前 R03 页面保留待开发入口。
3. **数据库写入和端到端验收。** A1 资产维护、A2 开卡/绑车和月结确认、B 启停/核价/支付、C 工单流转、D 对账审批和开票仍待接入。推荐指定一个可写的独立测试库及演示账号，确认可执行的读写场景，再跑真实登录和事务回归。现有 `EV_B_TEST` 本次只做只读验证。
4. **档案停用与登录策略。** 现有认证按账号和角色状态判定登录资格，自身及企业查询额外要求有效主体档案，场站分配由 SQL 检查有效员工档案。若需对离岗、请假、档案缺失或待审核的账号统一拒绝登录，请先确认各状态的处理规则。
