<#
Windows 后端服务启停脚本（对应 macOS 的 start_server.sh）
用法：
  .\start_server.ps1 start                      # 从机默认仅本机 127.0.0.1:8088
  .\start_server.ps1 -BindHost 0.0.0.0 start    # 主电脑开放局域网访问后台
  .\start_server.ps1 status
  .\start_server.ps1 stop

密钥与中心库地址从项目根目录 .env.local 或环境变量读取，不写入源码。
配置 DATABASE_URL 后各机直连主电脑 Docker 中心库，共用去重/上限/历史数据。
#>
param(
    [ValidateSet('start', 'stop', 'status')]
    [string]$Action = 'start',
    [string]$BindHost = '127.0.0.1',
    [int]$Port = 8088
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root 'backend'
$EnvFile = Join-Path $Root '.env.local'

function Read-EnvValue([string]$Key) {
    if (-not (Test-Path $EnvFile)) { return $null }
    $line = Get-Content $EnvFile -Encoding UTF8 |
        Where-Object { $_ -match "^\s*$Key=" } | Select-Object -First 1
    if (-not $line) { return $null }
    return ($line -replace "^\s*$Key=", '').Trim().Trim('"', "'")
}

function Load-Config {
    if (-not $env:DEEPSEEK_API_KEY) {
        $env:DEEPSEEK_API_KEY = Read-EnvValue 'DEEPSEEK_API_KEY'
    }
    if (-not $env:DEEPSEEK_API_KEY) {
        Write-Host '未找到 DEEPSEEK_API_KEY：请设置环境变量或在项目根目录创建 .env.local' -ForegroundColor Yellow
    }
    if (-not $env:DATABASE_URL) {
        $env:DATABASE_URL = Read-EnvValue 'DATABASE_URL'
    }
    if ($env:DATABASE_URL) {
        $safeHost = ($env:DATABASE_URL -split '@', 2)[-1]
        Write-Host "中心数据库: $safeHost" -ForegroundColor Cyan
    } else {
        Write-Host '数据库: 本机 SQLite' -ForegroundColor Cyan
    }
    if (-not $env:SYNC_TOKEN) {
        $env:SYNC_TOKEN = Read-EnvValue 'SYNC_TOKEN'
    }
}

function Get-Listener {
    return Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
}

switch ($Action) {
    'start' {
        $listener = Get-Listener
        if ($listener) {
            Write-Host "端口 $Port 已被监听（PID: $(($listener | Select-Object -ExpandProperty OwningProcess -Unique) -join ',')）" -ForegroundColor Yellow
            Write-Host '如需重启，请先执行: .\start_server.ps1 stop'
            exit 1
        }
        Load-Config
        Write-Host "启动后端服务（http://$BindHost:$Port）..." -ForegroundColor Green
        Push-Location $Backend
        try {
            python -m uvicorn app.main:app --host $BindHost --port $Port
        } finally {
            Pop-Location
        }
    }
    'stop' {
        $listener = Get-Listener
        if (-not $listener) {
            Write-Host "端口 $Port 无监听进程"
            exit 0
        }
        $pids = $listener | Select-Object -ExpandProperty OwningProcess -Unique
        Write-Host "停止监听 $Port 的进程: $($pids -join ',')"
        $pids | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
        Write-Host '已停止'
    }
    'status' {
        $listener = Get-Listener
        if ($listener) {
            Write-Host "监听进程 PID: $(($listener | Select-Object -ExpandProperty OwningProcess -Unique) -join ',')"
        } else {
            Write-Host '后端未运行'
        }
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 3 |
                ConvertTo-Json -Compress
        } catch {
            Write-Host '接口无响应' -ForegroundColor Yellow
        }
    }
}
