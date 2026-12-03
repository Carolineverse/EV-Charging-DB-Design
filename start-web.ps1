param([string]$PythonExecutable=$env:EV_PYTHON)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$backendRoot = Join-Path $projectRoot '04_SQL脚本与数据库实施'
$pythonPath = Join-Path $backendRoot '.venv/Scripts/python.exe'
if ($PythonExecutable) { $pythonPath = $PythonExecutable }
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonPath = Join-Path (Split-Path $projectRoot) 'EV-Charging-DB-Design/04_SQL脚本与数据库实施/.venv/Scripts/python.exe'
}
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw '请先在后端目录创建 .venv 并按 requirements.txt 安装依赖。'
}
foreach ($port in @(8015, 5175)) {
    $listener = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($listener) { throw "端口 $port 已占用，请检查已有服务。新版使用 8015 和 5175。" }
}
$logRoot = Join-Path $projectRoot '.local'
New-Item -ItemType Directory -Force $logRoot | Out-Null
$env:PYTHONPATH = Join-Path $backendRoot 'src'
$env:EV_DB_ODBC = 'DRIVER={ODBC Driver 18 for SQL Server};SERVER=.\SQLEXPRESS;DATABASE=EV_WEB_TEST;Trusted_Connection=yes;TrustServerCertificate=yes'
$env:EV_WEB_API_TARGET = 'http://127.0.0.1:8015'
$env:EV_DEVICE_BACKEND = 'local'
$env:EV_TARIFF_DRAFTS_ENABLED = '1'
$env:EV_TARIFF_REVIEWS_ENABLED = '1'
$env:EV_PUBLIC_TARIFF_PUBLICATION_ENABLED = '1'
$env:EV_SETTLEMENT_GENERATION_ENABLED = '1'
$env:EV_SETTLEMENT_DIFFERENCES_ENABLED = '1'
$env:EV_SETTLEMENT_CONFIRMATION_ENABLED = '1'
$env:EV_SETTLEMENT_REFUNDS_ENABLED = '1'
$env:EV_SETTLEMENT_CARRYOVERS_ENABLED = '1'
$env:EV_SETTLEMENT_INVOICES_ENABLED = '1'
$env:EV_SETTLEMENT_SUPPLEMENTS_ENABLED = '1'
$env:EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED = '1'
$env:EV_ENTERPRISE_MONTHLY_GENERATION_ENABLED = '1'
$env:EV_PERSONAL_INVOICE_INTAKE_ENABLED = '1'
$env:EV_CUSTOMER_FEEDBACK_ENABLED = '1'
$env:EV_MANUAL_FEEDBACK_ALARMS_ENABLED = '1'
$env:EV_ALARM_CHECKS_ENABLED = '1'
$env:EV_INSPECTIONS_ENABLED = '1'
$env:EV_INSPECTION_RECHECK_ENABLED = '1'
$env:EV_STRUCTURED_PARTS_ENABLED = '1'
$env:EV_MARKETING_ENABLED = '1'
$env:EV_COUPON_CHECKOUT_ENABLED = '1'
$api = Start-Process -FilePath $pythonPath -ArgumentList @('-m', 'uvicorn', 'evplatform.web.app:app', '--host', '127.0.0.1', '--port', '8015') -WorkingDirectory $backendRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logRoot 'api.log') -RedirectStandardError (Join-Path $logRoot 'api-error.log')
$vitePath = Join-Path $projectRoot 'frontend/node_modules/vite/bin/vite.js'
if (-not (Test-Path -LiteralPath $vitePath)) {
    Stop-Process -Id $api.Id
    throw '请先在 frontend 目录运行 npm ci。'
}
$web = Start-Process -FilePath (Get-Command node).Source -ArgumentList @('node_modules/vite/bin/vite.js', '--port', '5175', '--strictPort') -WorkingDirectory (Join-Path $projectRoot 'frontend') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logRoot 'web.log') -RedirectStandardError (Join-Path $logRoot 'web-error.log')
$device = Start-Process -FilePath $pythonPath -ArgumentList @('-m', 'evplatform.device_service') -WorkingDirectory $backendRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logRoot 'device.log') -RedirectStandardError (Join-Path $logRoot 'device-error.log')
Write-Host "新版前端 http://127.0.0.1:5175"
Write-Host "API 文档 http://127.0.0.1:8015/api/docs"
Write-Host "进程编号 API=$($api.Id) Web=$($web.Id) Device=$($device.Id)"
