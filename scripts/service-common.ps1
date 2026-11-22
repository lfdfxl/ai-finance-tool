#Requires -Version 5.1
<#
.SYNOPSIS
    AI 金融数据工具 —— 服务状态探测公共库（启动/停止脚本共用）。

.DESCRIPTION
    只解决一个问题：查清「后台到底在不在跑、跑的是不是我自己的服务」，
    并给出可复核的结论。所有判断建立在两条相互独立的证据上：

      证据 A · 端口监听进程：Get-NetTCPConnection 优先，不可用时回退解析 netstat
      证据 B · 进程命令行：Win32_Process.CommandLine 必须同时命中 uvicorn 与 app.main

    单看端口会把「别的程序占了我的端口」误判成服务在跑；单看进程名会把
    任意 python 进程当成服务。两条证据交叉验证后才敢下结论，也才敢动进程。

. 设计红线（重要，不要为省事放宽）
    1. 只允许结束「命令行确认为本服务」的进程。
       端口被无关程序占用时一律拒绝操作（退出码 2）—— 绝不猜、绝不误杀。
    2. PID 文件只是辅助线索，不作为杀进程依据。
       PID 会被系统复用，必须先过证据 A/B 复核，否则可能杀掉不相关的程序。
    3. 每个判定都打印依据与理由，不静默处理、不掩盖失败。

.NOTES
    作者: WorkBuddy    更新: 2026-09-15
    文件编码: UTF-8 with BOM
        PowerShell 5.1 依赖 BOM 才能正确解析文件内的中文字符串字面量。
        控制台输出不做任何编码改写，直接跟随控制台当前代码页（中文系统为 936），
        以保证双击运行时中文不乱码。请勿把本文件另存为 ANSI 或 UTF-8 无 BOM。
#>

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

#: 判定「本服务」必须同时命中的两个命令行特征。
#: 只用 uvicorn 会把用户其它 uvicorn 项目误判；只用 app.main 会漏掉非 uvicorn 启动方式。
$script:MarkerRunner = 'uvicorn'
$script:MarkerApp = 'app[./\\]main'

#: 退出码约定（脚本与调用方共用）
$script:ExitOk = 0             # 成功
$script:ExitPrecondition = 1   # 前置条件不满足（找不到 Python / 依赖缺失 / venv 创建失败）
$script:ExitPortConflict = 2   # 端口被无关进程占用，拒绝操作
$script:ExitStartFailed = 3    # 启动后健康检查失败或进程提前退出
$script:ExitUnexpected = 4     # 其它未预期错误

# ============================================================ 输出

function Write-Title {
    param([string]$Text)
    Write-Host ""
    Write-Host ("  " + $Text) -ForegroundColor Cyan
    Write-Host ("  " + ('-' * 58)) -ForegroundColor DarkGray
}

function Write-Info  { param([string]$Text) Write-Host ("  [-] " + $Text) -ForegroundColor Gray }
function Write-Ok    { param([string]$Text) Write-Host ("  [OK] " + $Text) -ForegroundColor Green }
function Write-Warn  { param([string]$Text) Write-Host ("  [!] " + $Text) -ForegroundColor Yellow }
function Write-Err   { param([string]$Text) Write-Host ("  [X] " + $Text) -ForegroundColor Red }
function Write-Note  { param([string]$Text) Write-Host ("      " + $Text) -ForegroundColor DarkGray }

function Write-Decision {
    <# 打印一条「判定」：把结论和依据一起说清楚，避免只给结果不给理由。 #>
    param([string]$Text)
    Write-Host ("  => " + $Text) -ForegroundColor Magenta
}

# ============================================================ 路径与配置

function New-ProjectPaths {
    <#
    .SYNOPSIS
        由调用脚本自身位置推导项目路径。
    .DESCRIPTION
        刻意不在脚本里写任何绝对路径字面量：项目目录名可能含中文/空格，
        硬编码会把编码问题固化进脚本文件；运行时推导则由操作系统负责还原。
    #>
    param([Parameter(Mandatory = $true)][string]$ScriptRoot)

    $root = Split-Path -Parent $ScriptRoot
    $backend = Join-Path $root 'backend'
    $runDir = Join-Path $root '.run'
    $logDir = Join-Path $root 'logs'

    return @{
        Root      = $root
        Backend   = $backend
        Scripts   = $ScriptRoot
        EnvFile   = Join-Path $backend '.env'
        EnvSample = Join-Path $backend '.env.example'
        RunDir    = $runDir
        LogDir    = $logDir
        PidFile   = Join-Path $runDir 'backend.pid'
        OutLog    = Join-Path $logDir 'backend.out.log'
        ErrLog    = Join-Path $logDir 'backend.err.log'
    }
}

function Read-DotEnvFile {
    <# 解析 KEY=VALUE 形式的 .env；支持 # 注释、等号两侧空格、成对引号。#>
    param([string]$Path)

    $map = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $map }

    foreach ($line in @(Get-Content -LiteralPath $Path -Encoding UTF8)) {
        $text = $line.Trim()
        if ($text -eq '' -or $text.StartsWith('#')) { continue }

        $eq = $text.IndexOf('=')
        if ($eq -lt 1) { continue }

        $key = $text.Substring(0, $eq).Trim()
        $value = $text.Substring($eq + 1).Trim()

        if ($value.Length -ge 2) {
            $first = $value.Substring(0, 1)
            $last = $value.Substring($value.Length - 1, 1)
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        if ($key -ne '') { $map[$key] = $value }
    }
    return $map
}

function Get-ServiceConfig {
    <#
    .SYNOPSIS
        汇总监听地址、端口与应用启动参数。
    .DESCRIPTION
        优先级：进程环境变量（AFFIN_HOST/AFFIN_PORT）> backend\.env > 内置默认值。
        .env 中的 HOST/PORT 仅供本套脚本使用，应用自身不读取这两项
        （Settings 配置了 extra="ignore"，因此共存不会报错）。
    #>
    param([Parameter(Mandatory = $true)][hashtable]$Paths)

    $fileEnv = Read-DotEnvFile -Path $Paths.EnvFile

    $bindHost = '127.0.0.1'
    $port = 8848
    if ($fileEnv.ContainsKey('HOST') -and $fileEnv['HOST'] -ne '') { $bindHost = [string]$fileEnv['HOST'] }
    if ($fileEnv.ContainsKey('PORT') -and $fileEnv['PORT'] -ne '') { $port = [int]$fileEnv['PORT'] }

    # 环境变量优先级最高，便于临时切端口而不改文件
    if ($env:AFFIN_HOST) { $bindHost = [string]$env:AFFIN_HOST }
    if ($env:AFFIN_PORT) { $port = [int]$env:AFFIN_PORT }

    # 探针固定走回环地址：即使绑定 0.0.0.0，本机探针也不必出网卡
    $probeHost = $bindHost
    if ($bindHost -eq '0.0.0.0' -or $bindHost -eq '::' -or $bindHost -eq '*') { $probeHost = '127.0.0.1' }

    $chain = 'eastmoney,sample'
    if ($fileEnv.ContainsKey('DATA_PROVIDER_CHAIN') -and $fileEnv['DATA_PROVIDER_CHAIN'] -ne '') {
        $chain = [string]$fileEnv['DATA_PROVIDER_CHAIN']
    }
    if ($env:DATA_PROVIDER_CHAIN) { $chain = [string]$env:DATA_PROVIDER_CHAIN }

    $logLevel = 'info'
    if ($fileEnv.ContainsKey('LOG_LEVEL') -and $fileEnv['LOG_LEVEL'] -ne '') {
        $logLevel = ([string]$fileEnv['LOG_LEVEL']).ToLower()
    }

    return @{
        BindHost      = $bindHost
        Port          = $port
        ProbeHost     = $probeHost
        ProviderChain = $chain
        LogLevel      = $logLevel
        EnvFileUsed   = (Test-Path -LiteralPath $Paths.EnvFile)
        HealthUrl     = "http://$probeHost`:$port/api/v1/health"
        BaseUrl       = "http://$probeHost`:$port/"
    }
}

# ============================================================ 进程与端口

function Get-SafeProperty {
    <# 安全取值：对象或属性缺失时返回默认值，避免 StrictMode 下抛异常。#>
    param($Object, [string]$Name, $Default = $null)

    if ($null -eq $Object) { return $Default }
    $names = @($Object.PSObject.Properties.Name)
    if ($names -contains $Name) { return $Object.PSObject.Properties[$Name].Value }
    return $Default
}

function Get-ListenerPids {
    <# 取监听指定端口的进程 ID 列表（可能多个）。#>
    param([Parameter(Mandatory = $true)][int]$Port)

    $found = New-Object System.Collections.ArrayList

    if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) {
        try {
            $conns = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
            foreach ($c in $conns) {
                $owner = [int]$c.OwningProcess
                if ($owner -gt 0 -and -not $found.Contains($owner)) { [void]$found.Add($owner) }
            }
        } catch {
            # 端口无监听或 cmdlet 被策略禁用，交给 netstat 回退
        }
    }

    if ($found.Count -eq 0) {
        # 回退：解析 netstat。同时限定 LISTENING 与本端口，避免误取已建立连接的对端端口。
        $pattern = ':' + $Port + '\s'
        foreach ($line in @(& netstat.exe -ano -p tcp 2>$null)) {
            if ($line -notmatch 'LISTENING') { continue }
            if ($line -notmatch $pattern) { continue }

            $cols = @($line.Trim() -split '\s+')
            $tail = $cols[$cols.Length - 1]
            $num = 0
            if ([int]::TryParse($tail, [ref]$num) -and $num -gt 0 -and -not $found.Contains($num)) {
                [void]$found.Add($num)
            }
        }
    }

    return @($found | Sort-Object)
}

function Get-ProcessRecord {
    <# 取单个进程的关键信息；进程不存在或无权限时返回 $null。#>
    param([Parameter(Mandatory = $true)][int]$TargetPid)

    $raw = $null
    try {
        $raw = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $TargetPid" -ErrorAction Stop
    } catch {
        try { $raw = Get-WmiObject -Class Win32_Process -Filter "ProcessId = $TargetPid" -ErrorAction Stop } catch { return $null }
    }
    if ($null -eq $raw) { return $null }

    $cmdLine = [string](Get-SafeProperty -Object $raw -Name 'CommandLine' -Default '')
    $exePath = [string](Get-SafeProperty -Object $raw -Name 'ExecutablePath' -Default '')
    $created = Get-SafeProperty -Object $raw -Name 'CreationDate' -Default $null
    $parent = [int](Get-SafeProperty -Object $raw -Name 'ParentProcessId' -Default 0)

    return @{
        ProcessId      = $TargetPid
        Name           = [string](Get-SafeProperty -Object $raw -Name 'Name' -Default '')
        CommandLine    = $cmdLine
        ExecutablePath = $exePath
        ParentProcessId = $parent
        StartedAt      = $created
    }
}

function Test-IsServiceCommandLine {
    <# 证据 B：命令行是否为本服务（必须同时命中 uvicorn 与 app.main）。#>
    param([string]$CommandLine)

    if ([string]::IsNullOrWhiteSpace($CommandLine)) { return $false }
    if ($CommandLine -notmatch $script:MarkerRunner) { return $false }
    if ($CommandLine -notmatch $script:MarkerApp) { return $false }
    return $true
}

function Get-DeclaredPort {
    <# 从命令行里取 --port 声明的端口，取不到返回 $null。#>
    param([string]$CommandLine)

    if ([string]::IsNullOrWhiteSpace($CommandLine)) { return $null }
    if ($CommandLine -match '--port[\s=]+(\d+)') { return [int]$Matches[1] }
    return $null
}

function Find-ServiceProcesses {
    <#
    .SYNOPSIS
        全盘扫描所有 python 进程，返回命令行确认为本服务的进程列表。
    .DESCRIPTION
        不仅扫描配置端口上的进程，而是扫全部 —— 这样能发现「手工在别的端口起过一份」
        的遗留实例，把后台真实情况完整呈现给用户，而不是只看到配置端口那一个。
    #>
    $result = New-Object System.Collections.ArrayList

    $candidates = @()
    try {
        $candidates = @(Get-CimInstance -ClassName Win32_Process -Filter "Name LIKE '%python%'" -ErrorAction Stop)
    } catch {
        try { $candidates = @(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop) } catch { return $result }
    }

    foreach ($p in $candidates) {
        $cmdLine = [string](Get-SafeProperty -Object $p -Name 'CommandLine' -Default '')
        if (-not (Test-IsServiceCommandLine -CommandLine $cmdLine)) { continue }

        [void]$result.Add(@{
            ProcessId       = [int](Get-SafeProperty -Object $p -Name 'ProcessId' -Default 0)
            Name            = [string](Get-SafeProperty -Object $p -Name 'Name' -Default '')
            CommandLine     = $cmdLine
            ExecutablePath  = [string](Get-SafeProperty -Object $p -Name 'ExecutablePath' -Default '')
            ParentProcessId = [int](Get-SafeProperty -Object $p -Name 'ParentProcessId' -Default 0)
            StartedAt       = (Get-SafeProperty -Object $p -Name 'CreationDate' -Default $null)
        })
    }
    return $result
}

function Test-ProcessAlive {
    param([Parameter(Mandatory = $true)][int]$TargetPid)
    return ($null -ne (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue))
}

function Stop-ServiceProcessTree {
    <#
    .SYNOPSIS
        结束本服务进程（含其子进程）。
    .DESCRIPTION
        实现说明（诚实披露能力边界）：
        服务以隐藏窗口的分离进程运行，没有可交互控制台，无法从外部投递 Ctrl+C，
        因此拿不到 uvicorn 的优雅停机路径，只能终止进程。
        这对数据是安全的：SQLite 已开启 WAL 且 synchronous=NORMAL，
        异常终止不会损坏库文件（最多回放 WAL，不会丢已提交事务）。

        调用方必须先完成身份复核，本函数不做身份判断。
    #>
    param(
        [Parameter(Mandatory = $true)][int]$TargetPid,
        [int]$GracefulWaitSeconds = 4
    )

    if (-not (Test-ProcessAlive -TargetPid $TargetPid)) {
        return @{ Stopped = $true; AlreadyGone = $true; Method = 'none' }
    }

    # 第一步：常规终止。对控制台进程而言这已足够，同时保留未来接入优雅停机的接口。
    try { Stop-Process -Id $TargetPid -ErrorAction Stop } catch { }

    $deadline = (Get-Date).AddSeconds($GracefulWaitSeconds)
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-ProcessAlive -TargetPid $TargetPid)) {
            return @{ Stopped = $true; AlreadyGone = $false; Method = 'Stop-Process' }
        }
        Start-Sleep -Milliseconds 200
    }

    # 第二步：整棵进程树强制结束（uvicorn --reload 会派生子进程，需连坐）
    & taskkill.exe /PID $TargetPid /T /F 2>&1 | Out-Null
    Start-Sleep -Milliseconds 600

    $alive = Test-ProcessAlive -TargetPid $TargetPid
    return @{ Stopped = (-not $alive); AlreadyGone = $false; Method = 'taskkill /T /F' }
}

# ============================================================ 健康探针

function Get-ServiceHealth {
    <#
    .SYNOPSIS
        请求 /api/v1/health，判据是业务响应码 code = OK。
    .DESCRIPTION
        只检查 HTTP 可达不够：端口被无关程序占用时也可能返回 200。
        因此要求返回体里有 code=OK，才算「本服务真的活着」。
    #>
    param([Parameter(Mandatory = $true)][string]$Url, [int]$TimeoutSeconds = 3)

    try {
        $body = Invoke-RestMethod -Uri $Url -Method Get -TimeoutSec $TimeoutSeconds -ErrorAction Stop
    } catch {
        return @{ Ok = $false; Reason = 'HTTP 请求失败：' + $_.Exception.Message; Body = $null; Providers = @() }
    }

    $code = [string](Get-SafeProperty -Object $body -Name 'code' -Default '')
    if ($code -ne 'OK') {
        return @{ Ok = $false; Reason = "响应 code=$code（期望 OK）"; Body = $body; Providers = @() }
    }

    $data = Get-SafeProperty -Object $body -Name 'data' -Default $null
    $providerList = @()
    $rawProviders = Get-SafeProperty -Object $data -Name 'providers' -Default @()
    foreach ($p in @($rawProviders)) {
        $name = [string](Get-SafeProperty -Object $p -Name 'name' -Default '?')
        $avail = Get-SafeProperty -Object $p -Name 'available' -Default $false
        $providerList += ("{0}{1}" -f $name, $(if ($avail) { '' } else { '(不可用)' }))
    }

    return @{
        Ok        = $true
        Reason    = '健康检查通过'
        Body      = $body
        Providers = $providerList
        Database  = [string](Get-SafeProperty -Object $data -Name 'database' -Default '?')
    }
}

# ============================================================ PID 文件

function Read-ServicePidFile {
    param([Parameter(Mandatory = $true)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    try {
        $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
        if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
        $obj = $raw | ConvertFrom-Json
        $targetPid = [int](Get-SafeProperty -Object $obj -Name 'pid' -Default 0)
        if ($targetPid -le 0) { return $null }
        return @{
            ProcessId   = $targetPid
            Host        = [string](Get-SafeProperty -Object $obj -Name 'host' -Default '')
            Port        = [int](Get-SafeProperty -Object $obj -Name 'port' -Default 0)
            StartedAt   = [string](Get-SafeProperty -Object $obj -Name 'startedAt' -Default '')
            Origin      = [string](Get-SafeProperty -Object $obj -Name 'origin' -Default 'unknown')
            PythonPath  = [string](Get-SafeProperty -Object $obj -Name 'python' -Default '')
        }
    } catch {
        return $null
    }
}

function Write-ServicePidFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][int]$TargetPid,
        [string]$BindHost = '',
        [int]$Port = 0,
        [string]$PythonPath = '',
        [string]$Origin = 'script'
    )

    $dir = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }

    $payload = [ordered]@{
        pid       = $TargetPid
        host      = $BindHost
        port      = $Port
        python    = $PythonPath
        origin    = $Origin
        startedAt = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    }
    ($payload | ConvertTo-Json) | Set-Content -LiteralPath $Path -Encoding UTF8
}

function Remove-ServicePidFile {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (Test-Path -LiteralPath $Path) {
        Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        return $true
    }
    return $false
}

# ============================================================ 快照（两条证据的汇合点）

function Get-ServiceSnapshot {
    <#
    .SYNOPSIS
        一次性收集后台的全部事实，供启动/停止脚本做同一个判断。
    .DESCRIPTION
        返回字段含义：
          ListenerPids        : 监听配置端口的进程 ID（证据 A）
          ServiceListenerPids : 其中「确认为本服务」的（证据 A ∩ 证据 B）—— 这才是占用者
          ForeignListenerPids : 其中「不是本服务」的 —— 危险，绝不能碰
          ServiceProcesses    : 全盘扫描到的本服务进程（含跑在其它端口的遗留实例）
          Health              : 健康探针结果
          PidFile             : PID 文件内容（辅助线索）
    #>
    param(
        [Parameter(Mandatory = $true)][hashtable]$Paths,
        [Parameter(Mandatory = $true)][hashtable]$Config,
        [int]$HealthTimeoutSeconds = 3
    )

    $listenerPids = @(Get-ListenerPids -Port $Config.Port)

    $serviceListeners = New-Object System.Collections.ArrayList
    $foreignListeners = New-Object System.Collections.ArrayList
    foreach ($pidValue in $listenerPids) {
        $record = Get-ProcessRecord -TargetPid $pidValue
        if ($null -eq $record) {
            # 进程信息取不到（权限不足或已退出）：归类为「不明占用者」，宁可保守
            [void]$foreignListeners.Add(@{ ProcessId = $pidValue; Name = '(无法读取)'; CommandLine = ''; Unknown = $true })
            continue
        }
        if (Test-IsServiceCommandLine -CommandLine $record.CommandLine) {
            [void]$serviceListeners.Add($record)
        } else {
            [void]$foreignListeners.Add($record)
        }
    }

    return @{
        ListenerPids        = $listenerPids
        ServiceListenerPids = @($serviceListeners)
        ForeignListenerPids = @($foreignListeners)
        ServiceProcesses    = @(Find-ServiceProcesses)
        Health              = Get-ServiceHealth -Url $Config.HealthUrl -TimeoutSeconds $HealthTimeoutSeconds
        PidFile             = Read-ServicePidFile -Path $Paths.PidFile
    }
}

function Write-SnapshotReport {
    <# 把快照渲染成人类可读的「当前后台情况」。#>
    param(
        [Parameter(Mandatory = $true)][hashtable]$Snapshot,
        [Parameter(Mandatory = $true)][hashtable]$Config,
        [string]$PidFilePath = ''
    )

    Write-Title '当前后台情况'

    $listeners = @($Snapshot.ListenerPids)
    if ($listeners.Count -eq 0) {
        Write-Info ("端口 {0}:{1} 无监听进程" -f $Config.BindHost, $Config.Port)
    } else {
        Write-Info ("端口 {0}:{1} 监听进程：{2}" -f $Config.BindHost, $Config.Port, ($listeners -join ', '))
    }

    foreach ($p in @($Snapshot.ServiceListenerPids)) {
        $declared = Get-DeclaredPort -CommandLine $p.CommandLine
        Write-Ok ("PID {0} {1} —— 确认为本服务{2}" -f `
            $p.ProcessId, $p.Name, $(if ($declared) { "（声明端口 $declared）" } else { '' }))
    }
    foreach ($p in @($Snapshot.ForeignListenerPids)) {
        Write-Warn ("PID {0} {1} —— 占用了端口，但命令行不是本服务" -f $p.ProcessId, $p.Name)
    }

    # 端口上正在监听的那些已经播报过了，这里只处理剩下的本服务进程，
    # 并且要分清「正常的父子关系」和「真正跑到别处的遗留实例」——
    # 后者才需要用户关注，混在一起报警会让人误判成有僵尸进程。
    $listenerParentPids = @()
    foreach ($l in @($Snapshot.ServiceListenerPids)) {
        $listenerParentPids += [int]$l.ParentProcessId
    }

    $launcherParents = @()
    $strayProcesses = @()
    foreach ($p in @($Snapshot.ServiceProcesses)) {
        if ($listeners -contains $p.ProcessId) { continue }

        if ($listenerParentPids -contains $p.ProcessId) {
            # venv 的 python.exe 是个启动器，会派生出真正的解释器去监听端口：
            # 父子命令行一模一样，父进程自己不监听。这是正常形态，不是僵尸实例。
            $launcherParents += $p
            continue
        }
        if ($listeners -contains $p.ParentProcessId) {
            # uvicorn --reload 模式派生的子进程，父子都命中命令行特征，不单独播报
            continue
        }

        $strayProcesses += $p
    }

    foreach ($p in $launcherParents) {
        Write-Ok ("PID {0} —— 本服务的父进程（由它派生出正在监听的子进程，自身不监听端口，属正常）" -f $p.ProcessId)
    }
    foreach ($p in $strayProcesses) {
        $declared = Get-DeclaredPort -CommandLine $p.CommandLine
        Write-Warn ("PID {0} 是本服务进程，但不在端口 {1} 上监听{2}" -f `
            $p.ProcessId, $Config.Port, $(if ($declared) { "（声明端口 $declared）" } else { '' }))
    }
    if ($listeners.Count -eq 0 -and @($Snapshot.ServiceProcesses).Count -eq 0) {
        Write-Info '未发现本服务进程'
    }

    if ($Snapshot.Health.Ok) {
        $providers = @($Snapshot.Health.Providers) -join ', '
        Write-Ok ("健康检查通过：{0}" -f $Config.HealthUrl)
        Write-Note ("数据库 {0} · 数据源 {1}" -f $Snapshot.Health.Database, $providers)
    } else {
        Write-Warn ("健康检查未通过：{0}" -f $Snapshot.Health.Reason)
    }

    if ($null -ne $Snapshot.PidFile) {
        $shown = $Snapshot.PidFile
        if ($PidFilePath -ne '') { $shown = $PidFilePath }
        Write-Info ("PID 文件：{0}" -f $shown)
        Write-Note ("记录 PID {0} · 端口 {1} · 启动于 {2} · 来源 {3}" -f `
            $Snapshot.PidFile.ProcessId, $Snapshot.PidFile.Port, `
            $Snapshot.PidFile.StartedAt, $Snapshot.PidFile.Origin)
    } else {
        Write-Info 'PID 文件：不存在'
    }
}

function Test-PidFileConsistent {
    <#
    .SYNOPSIS
        校验 PID 文件是否仍指向本服务进程。
    .DESCRIPTION
        PID 会被系统复用，因此文件里的 PID 存在 ≠ 它就是本服务。
        必须复核进程命令行，不一致就判定为「陈旧 PID 文件」。
    #>
    param($PidFileEntry)

    if ($null -eq $PidFileEntry) { return @{ Usable = $false; Reason = '无 PID 文件' } }

    $record = Get-ProcessRecord -TargetPid $PidFileEntry.ProcessId
    if ($null -eq $record) { return @{ Usable = $false; Reason = 'PID 已不存在' } }
    if (-not (Test-IsServiceCommandLine -CommandLine $record.CommandLine)) {
        return @{ Usable = $false; Reason = "PID {0} 已被其它程序复用（{1}）" -f $record.ProcessId, $record.Name }
    }
    return @{ Usable = $true; Reason = 'PID 文件指向本服务进程'; Record = $record }
}

# ============================================================ Python 解释器

#: 项目要求的最低 Python 版本（与 DELIVERY.md 的「Python 3.11+」口径一致）
$script:MinPythonVersion = [version]'3.11'

function Invoke-PythonProbe {
    <#
    .SYNOPSIS
        用指定解释器跑一小段代码，拿到完整输出。
    .DESCRIPTION
        这里必须临时把 $ErrorActionPreference 放回 Continue：
        native 程序往 stderr 写东西时，Stop 模式会把它变成终止性错误，
        真实报错（例如 ModuleNotFoundError: fastapi）会被吞掉，只剩一行
        「Traceback (most recent call last):」—— 等于没给出原因。

        另一个必须记住的坑：PowerShell 5.1 向 native 程序传参时会剥掉参数里的
        双引号，所以经本函数传给 python -c 的代码必须是「无引号 or 只用单引号」。
        需要双引号时请写成 Python 单引号，并在 PowerShell 单引号串里用 '' 转义。
    #>
    param(
        [Parameter(Mandatory = $true)][string]$PythonPath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [string]$WorkingDirectory = ''
    )

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $pushed = $false
    try {
        if ($WorkingDirectory -ne '' -and (Test-Path -LiteralPath $WorkingDirectory)) {
            Push-Location $WorkingDirectory
            $pushed = $true
        }
        $text = (& $PythonPath @Arguments 2>&1 | Out-String)
        return @{ Ok = ($LASTEXITCODE -eq 0); Text = $text.Trim() }
    } catch {
        return @{ Ok = $false; Text = $_.Exception.Message }
    } finally {
        if ($pushed) { Pop-Location }
        $ErrorActionPreference = $previous
    }
}

function Test-PythonRuntime {
    <#
    .SYNOPSIS
        一次调用同时探出「版本号」和「项目依赖是否齐全」。
    .DESCRIPTION
        刻意把版本探测和依赖导入塞进同一次 subprocess：
        每个候选只花一次进程启动的开销，候选多的机器上差别很明显。
        不使用 importlib.util.find_spec 做「只看一眼」的快速筛 ——
        包存在但装了错的版本时要等真正 import 才暴露出来。
    #>
    param([Parameter(Mandatory = $true)][string]$PythonPath)

    # 注意：传给 python -c 的代码里【不要出现双引号】。
    # PowerShell 5.1 把参数交给 native 程序时会剥掉其中的 "，python 收到
    # print(PYVER=%d.%d % ...) 会直接 SyntaxError，而且报错信息藏在 stderr 里
    # 极易被误读成「解释器不可用」。Python 侧统一用单引号，PS 侧用 '' 转义。
    $code = 'import sys; print(''PYVER=%d.%d'' % sys.version_info[:2]); ' +
            'import fastapi, uvicorn, sqlalchemy, pydantic, pydantic_settings; print(''DEPS-OK'')'
    $probe = Invoke-PythonProbe -PythonPath $PythonPath -Arguments @('-c', $code)

    $version = $null
    if ($probe.Text -match 'PYVER=(\d+)\.(\d+)') {
        $version = [version]($Matches[1] + '.' + $Matches[2])
    }

    $ok = ($probe.Ok -and $probe.Text -match 'DEPS-OK')
    $reason = ''
    if (-not $ok) {
        if ($null -eq $version) {
            $reason = '无法执行（不是可用的 Python 解释器）'
        } elseif ($probe.Text -match 'ModuleNotFoundError:\s*No module named\s*''?([A-Za-z0-9_\.]+)') {
            $reason = '缺少依赖：' + $Matches[1]
        } else {
            $lastLine = ($probe.Text -split "`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 1)
            $reason = '依赖导入失败：' + ([string]$lastLine).Trim()
        }
    }

    return @{ Ok = $ok; Version = $version; Reason = $reason; Text = $probe.Text }
}

function Test-PythonDependencies {
    <# 只要结论的薄封装，保留给需要「能不能跑本项目」单一判断的调用点。#>
    param([Parameter(Mandatory = $true)][string]$PythonPath)

    $runtime = Test-PythonRuntime -PythonPath $PythonPath
    if ($runtime.Ok) { return @{ Ok = $true; Reason = ''; Version = $runtime.Version } }
    return @{ Ok = $false; Reason = $runtime.Reason; Version = $runtime.Version }
}

function Test-PythonHasPip {
    <# 基础解释器必须自带 pip，否则建完 venv 也装不上依赖。#>
    param([Parameter(Mandatory = $true)][string]$PythonPath)

    $probe = Invoke-PythonProbe -PythonPath $PythonPath -Arguments @('-m', 'pip', '--version')
    return $probe.Ok
}

function Add-PythonCandidate {
    <# 去重后追加候选解释器；大小写不敏感，避免同一个解释器被反复探测。#>
    param(
        # 刻意不加 Mandatory：PowerShell 会把「空集合」判成未传参并直接报
        # 「无法将参数绑定到参数，因为该参数为空集合」，而调用方传的恰好是新建的空容器。
        [System.Collections.ArrayList]$List,
        [hashtable]$Seen,
        [string]$PythonPath,
        [string]$Source,
        [bool]$IsVenv = $false
    )
    if ($null -eq $List) { throw 'Add-PythonCandidate 需要一个已创建的 List 容器' }
    if ($null -eq $Seen) { throw 'Add-PythonCandidate 需要一个已创建的 Seen 集合' }

    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return }
    $path = $PythonPath.Trim().Trim([char]0x22).Trim()
    if ($path -eq '') { return }

    $key = $path.ToLowerInvariant()
    if ($Seen.ContainsKey($key)) { return }
    $Seen[$key] = $true

    [void]$List.Add(@{ Path = $path; Source = $Source; IsVenv = $IsVenv })
}

function Get-PythonCandidates {
    <#
    .SYNOPSIS
        按优先级列出候选解释器（越靠前越优先）。
    .DESCRIPTION
        候选来源，从「最明确」到「最靠猜」：
          1) 进程环境变量 AFFIN_PYTHON
          2) backend\.env 里的 PYTHON=（本套脚本专用键，应用自身不读该键）
          3) backend\.venv / .venv 项目虚拟环境
          4) PATH 上的 python.exe / python3.exe
          5) py 启动器的各版本选择器（-3.13 / -3.12 / -3.11 / -3.14 / -3）

        这里只负责「列出」，能不能用一律交给 Resolve-PythonInterpreter 实测。
        早先版本按「venv 目录存在即采用」偷懒，碰到只建了目录、依赖没装上的
        半成品 venv 会永久起不来 —— 不要退回那种写法。
    #>
    param([Parameter(Mandatory = $true)][hashtable]$Paths)

    $list = New-Object System.Collections.ArrayList
    $seen = @{}

    # 1) 显式指定优先
    if ($env:AFFIN_PYTHON) {
        Add-PythonCandidate -List $list -Seen $seen -PythonPath $env:AFFIN_PYTHON `
            -Source 'AFFIN_PYTHON 环境变量'
    }
    $fileEnv = Read-DotEnvFile -Path $Paths.EnvFile
    if ($fileEnv.ContainsKey('PYTHON') -and $fileEnv['PYTHON'] -ne '') {
        Add-PythonCandidate -List $list -Seen $seen -PythonPath ([string]$fileEnv['PYTHON']) `
            -Source 'backend\.env 的 PYTHON'
    }

    # 2) 项目虚拟环境
    Add-PythonCandidate -List $list -Seen $seen -IsVenv $true `
        -PythonPath (Join-Path (Join-Path $Paths.Backend '.venv') 'Scripts\python.exe') `
        -Source 'backend\.venv（项目虚拟环境）'
    Add-PythonCandidate -List $list -Seen $seen -IsVenv $true `
        -PythonPath (Join-Path (Join-Path $Paths.Root '.venv') 'Scripts\python.exe') `
        -Source '.venv（项目根虚拟环境）'

    # 3) PATH
    foreach ($name in @('python.exe', 'python3.exe')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) {
            Add-PythonCandidate -List $list -Seen $seen -PythonPath ([string]$cmd.Source) `
                -Source ('PATH 中的 ' + $name)
        }
    }

    # 4) py 启动器：把版本选择器解析成真实解释器路径
    #    版本顺序刻意把 3.13/3.12 放在 3.14 前面 —— 越接近本项目验证过的 3.13 越稳。
    $pyLauncher = Get-Command 'py.exe' -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($selector in @('-3.13', '-3.12', '-3.11', '-3.14', '-3')) {
            $probe = Invoke-PythonProbe -PythonPath ([string]$pyLauncher.Source) `
                -Arguments @($selector, '-c', 'import sys; print(sys.executable)')
            if (-not $probe.Ok) { continue }

            $real = (($probe.Text -split "`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 1)).Trim()
            if ($real -ne '' -and (Test-Path -LiteralPath $real)) {
                Add-PythonCandidate -List $list -Seen $seen -PythonPath $real `
                    -Source ('py ' + $selector + ' 启动器')
            }
        }
    }

    return $list
}

function Get-BasePythonForVenv {
    <#
    .SYNOPSIS
        挑一个能用来创建虚拟环境的基础解释器。
    .DESCRIPTION
        必须同时满足：文件存在、版本 >= 3.11、pip 可用，且不在待创建的 venv 目录内
        —— 用一个残缺 venv 去建 venv 会把残缺一路传下去。
    #>
    param(
        [Parameter(Mandatory = $true)][hashtable]$Paths,
        [Parameter(Mandatory = $true)][string]$ExcludePrefix
    )

    $reasons = @()
    $prefix = $ExcludePrefix.ToLowerInvariant()

    foreach ($candidate in @(Get-PythonCandidates -Paths $Paths)) {
        if (-not (Test-Path -LiteralPath $candidate.Path)) {
            $reasons += ($candidate.Source + '：文件不存在')
            continue
        }
        if ($candidate.Path.ToLowerInvariant().StartsWith($prefix)) {
            $reasons += ($candidate.Source + '：就在待创建的虚拟环境目录内，不能自举')
            continue
        }
        $runtime = Test-PythonRuntime -PythonPath $candidate.Path
        if ($null -eq $runtime.Version) {
            $reasons += ($candidate.Source + '：无法执行')
            continue
        }
        if ($runtime.Version -lt $script:MinPythonVersion) {
            $reasons += ('{0}：版本 {1} 低于 {2}' -f $candidate.Source, $runtime.Version, $script:MinPythonVersion)
            continue
        }
        if (-not (Test-PythonHasPip -PythonPath $candidate.Path)) {
            $reasons += ($candidate.Source + '：pip 不可用，装不了依赖')
            continue
        }
        return @{ Ok = $true; Path = $candidate.Path; Source = $candidate.Source;
                  Version = $runtime.Version; Reasons = $reasons }
    }

    return @{ Ok = $false; Path = ''; Source = ''; Version = $null; Reasons = $reasons }
}

function Move-AsideBrokenVenv {
    <#
    .SYNOPSIS
        把不可用/半成品的虚拟环境改名挪走（不删除）。
    .DESCRIPTION
        残骸留在原地的后果非常严重：下一轮扫描会把它当成「已有虚拟环境」再次采用，
        启动失败就变成永久的。挪走而不是删除，是为了不擅自销毁用户目录，出问题可还原。
    #>
    param(
        [Parameter(Mandatory = $true)][string]$VenvDir,
        [Parameter(Mandatory = $true)][string]$Reason
    )

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $target = $VenvDir + '.broken-' + $stamp
    try {
        Move-Item -LiteralPath $VenvDir -Destination $target -Force -ErrorAction Stop
    } catch {
        return @{ Ok = $false; Path = ''; Message = $_.Exception.Message }
    }

    Write-Warn ($Reason + '，已挪到 ' + (Split-Path -Leaf $target) + '（未删除，可自行清理）')
    return @{ Ok = $true; Path = $target; Message = '' }
}

function Write-PythonSkip {
    <# 就地播报被跳过的候选解释器：把原因留在它发生的位置，而不是等解析结束后补印。#>
    param(
        # 刻意不加 Mandatory：调用方传进来的恰好是「刚创建的空 ArrayList」，
        # PowerShell 会把空集合判成未传参并直接报「无法将参数绑定到参数，因为该参数为空集合」，
        # 表现为第一个被跳过的候选解释器就把整个启动流程打断。与 Add-PythonCandidate 保持同一约定。
        [System.Collections.ArrayList]$Rejected,
        [Parameter(Mandatory = $true)][string]$Reason
    )
    [void]$Rejected.Add($Reason)
    Write-Info ('已跳过：' + $Reason)
}

function Resolve-PythonInterpreter {
    <#
    .SYNOPSIS
        选出可用的 Python 解释器；必要时创建虚拟环境并安装依赖。
    .DESCRIPTION
        判定规则：
          1) 逐个候选实测「版本 + 依赖导入」，第一个通过的才采用。
             每个被跳过的候选都会给出具体原因（版本不够 / 缺哪个包），
             不做「目录存在就当它可用」的推断。
          2) 全部候选都不可用时，若允许自动安装：
             把不可用的 backend\.venv 挪开 -> 用满足条件的基础解释器重建 -> 装依赖 -> 复测。
             依赖装失败就把半成品一起挪走，绝不留残骸影响下一轮。
          3) 连基础解释器都找不到（例如 PATH 上只有低于 3.11 的 Python），
             明确报错并提示用 PYTHON= 指定，而不是含糊地说「启动失败」。
    #>
    param(
        [Parameter(Mandatory = $true)][hashtable]$Paths,
        [switch]$NoInstall
    )

    $rejected = New-Object System.Collections.ArrayList

    # ---- 1) 逐个候选实测
    foreach ($candidate in @(Get-PythonCandidates -Paths $Paths)) {
        if (-not (Test-Path -LiteralPath $candidate.Path)) {
            Write-PythonSkip -Rejected $rejected -Reason ($candidate.Source + ' —— 文件不存在')
            continue
        }

        $runtime = Test-PythonRuntime -PythonPath $candidate.Path
        if ($null -eq $runtime.Version) {
            Write-PythonSkip -Rejected $rejected -Reason ($candidate.Source + ' —— ' + $runtime.Reason)
            continue
        }
        if ($runtime.Version -lt $script:MinPythonVersion) {
            Write-PythonSkip -Rejected $rejected -Reason (('{0} —— 版本 {1} 低于要求的 {2}' -f `
                $candidate.Source, $runtime.Version, $script:MinPythonVersion))
            continue
        }
        if (-not $runtime.Ok) {
            Write-PythonSkip -Rejected $rejected -Reason ($candidate.Source + ' —— ' + $runtime.Reason)
            continue
        }

        return @{ Ok = $true; Path = $candidate.Path; Source = $candidate.Source;
                  Version = $runtime.Version; Rejected = @($rejected); Created = $false }
    }

    # ---- 2) 没有可用解释器
    if ($NoInstall) {
        return @{ Ok = $false; Rejected = @($rejected); Created = $false;
                  Reason = '未找到可用解释器（已用 -NoInstall 禁止自动安装环境）' }
    }

    $venvDir = Join-Path $Paths.Backend '.venv'
    $venvPython = Join-Path $venvDir 'Scripts\python.exe'

    # ---- 3) 现有 backend\.venv 不可用：先挪走，避免残骸被下一轮再次采用
    if (Test-Path -LiteralPath $venvDir) {
        $moved = Move-AsideBrokenVenv -VenvDir $venvDir -Reason '现有 backend\.venv 实测不可用'
        if (-not $moved.Ok) {
            return @{ Ok = $false; Rejected = @($rejected); Created = $false;
                      Reason = ('无法挪走不可用的 backend\.venv（' + $moved.Message + '），请手动删除该目录后重试') }
        }
    }

    # ---- 4) 找基础解释器
    $base = Get-BasePythonForVenv -Paths $Paths -ExcludePrefix $venvDir
    if (-not $base.Ok) {
        $hint = ''
        if ($base.Reasons.Count -gt 0) {
            $hint = '；候选解释器都不满足要求：' + (($base.Reasons | Select-Object -First 4) -join '；')
        }
        return @{ Ok = $false; Rejected = @($rejected); Created = $false
                  Reason = ('找不到 Python ' + $script:MinPythonVersion + '+ 且带 pip 的基础解释器，无法自动创建环境' + $hint + '。请安装 Python 3.11+，或在 backend\.env 里用 PYTHON= 指定解释器路径') }
    }

    Write-Warn ('未找到装好依赖的解释器，将创建 ' + $venvDir + ' 并安装依赖（首次执行需要几分钟）')
    Write-Note ('基础解释器：' + $base.Path + '（' + $base.Source + '，Python ' + $base.Version + '）')

    # ---- 5) 建 venv
    $made = Invoke-PythonProbe -PythonPath $base.Path -Arguments @('-m', 'venv', $venvDir)
    if (-not (Test-Path -LiteralPath $venvPython)) {
        return @{ Ok = $false; Rejected = @($rejected); Created = $false
                  Reason = ('创建虚拟环境失败：' + $made.Text) }
    }
    Write-Ok '虚拟环境已创建'

    # ---- 6) 装依赖
    $requirements = Join-Path $Paths.Backend 'requirements.txt'
    Write-Info ('安装依赖：' + $requirements)
    $installed = Invoke-PythonProbe -PythonPath $venvPython -Arguments @(
        '-m', 'pip', 'install', '--disable-pip-version-check', '-r', $requirements
    )

    if (-not $installed.Ok) {
        $tail = (($installed.Text -split "`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 5) -join ' / ')
        [void](Move-AsideBrokenVenv -VenvDir $venvDir -Reason '依赖安装失败，半成品虚拟环境不予保留')
        return @{ Ok = $false; Rejected = @($rejected); Created = $false
                  Reason = ('依赖安装失败：' + $tail) }
    }
    Write-Ok '依赖安装完成'

    # ---- 7) 复测
    $verify = Test-PythonRuntime -PythonPath $venvPython
    if (-not $verify.Ok) {
        return @{ Ok = $false; Rejected = @($rejected); Created = $false
                  Reason = ('新建的虚拟环境仍无法导入依赖：' + $verify.Reason) }
    }

    return @{ Ok = $true; Path = $venvPython; Source = 'backend\.venv（本次自动创建）';
              Version = $verify.Version; Rejected = @($rejected); Created = $true }
}


function Find-ServiceListenerPid {
    <# 找出「正在监听指定端口、且命令行确认为本服务」的进程 ID；没有则返回 0。#>
    param([Parameter(Mandatory = $true)][int]$Port)

    foreach ($listenerPid in @(Get-ListenerPids -Port $Port)) {
        $record = Get-ProcessRecord -TargetPid $listenerPid
        if ($null -eq $record) { continue }
        if (Test-IsServiceCommandLine -CommandLine $record.CommandLine) { return [int]$listenerPid }
    }
    return 0
}

function Start-BackendProcess {
    <#
    .SYNOPSIS
        拉起后端进程：stdout/stderr 落盘，脚本退出后服务继续运行。
    .DESCRIPTION
        两层，先试干净的那层：

          1) Start-Process -RedirectStandardOutput/-Error
             由 PowerShell 直接把文件句柄交给子进程，父脚本退出后重定向依然生效，
             返回的 PID 就是 python 本身。这是正常情况下应该走的路。

          2) .NET Process + cmd.exe 包装
             PowerShell 的老问题：环境块里若同时存在 PATH 与 Path 这类只差大小写的
             重复项，Start-Process 会抛「已添加项。字典中的关键字:"PATH"所添加的
             关键字:"Path"」；被外部工具注入过环境（含各种 shim）的会话很容易命中。
             此时改用 .NET 直接起一个 cmd.exe，把重定向交给 cmd 完成 ——
             父进程退出后重定向同样有效，不依赖 PowerShell 的命令实现。
             注意：这样拿到的 PID 是 cmd.exe 的，所以上层应以
             Find-ServiceListenerPid 的结果登记 PID 文件。
    .OUTPUTS
        @{ Ok; ProcessId; Method; Error }
    #>
    param(
        [Parameter(Mandatory = $true)][string]$PythonPath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string]$OutLog,
        [Parameter(Mandatory = $true)][string]$ErrLog
    )

    $firstError = ''

    # ---- 第 1 层
    try {
        $proc = Start-Process -FilePath $PythonPath -ArgumentList $Arguments `
            -WorkingDirectory $WorkingDirectory -WindowStyle Hidden `
            -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -PassThru -ErrorAction Stop
        if ($null -ne $proc -and [int]$proc.Id -gt 0) {
            return @{ Ok = $true; ProcessId = [int]$proc.Id; Method = 'Start-Process'; Error = '' }
        }
        $firstError = 'Start-Process 未返回有效进程对象'
    } catch {
        $firstError = $_.Exception.Message
    }

    # ---- 第 2 层
    try {
        $quoted = @(foreach ($arg in $Arguments) {
            if ($arg -match '[\s"]') { '"' + ($arg -replace '"', '\"') + '"' } else { $arg }
        })
        $line = '"' + $PythonPath + '" ' + ($quoted -join ' ') +
                ' 1> "' + $OutLog + '" 2> "' + $ErrLog + '"'

        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'cmd.exe'
        $psi.Arguments = '/d /s /c "' + $line + '"'
        $psi.WorkingDirectory = $WorkingDirectory
        # 关键：用 UseShellExecute = $true。
        # 内层 cmd.exe 会一直活到服务结束，若它继承了调用方的 stdout/stderr 句柄
        # （用脚本 / 管道 / CI 调用 start.bat 时就是这种情况），调用方会一直等这个
        # 句柄关闭，start.bat 迟迟不返回 —— 实测踩到过。ShellExecuteEx 不把父进程的
        # 句柄继承给子进程，换掉启动方式即可根治。
        # 服务自身的输出本来就由命令里的 1>/2> 落到日志文件，不依赖 PowerShell 重定向，
        # 因此这里不需要（也不能）再用 RedirectStandardOutput。
        $psi.UseShellExecute = $true
        $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden

        $child = New-Object System.Diagnostics.Process
        $child.StartInfo = $psi
        [void]$child.Start()
        if ([int]$child.Id -gt 0) {
            return @{ Ok = $true; ProcessId = [int]$child.Id; Method = 'cmd.exe 包装'; Error = $firstError }
        }
        return @{ Ok = $false; ProcessId = 0; Method = ''
                  Error = ('Start-Process 失败（' + $firstError + '）；cmd.exe 包装也未返回有效进程对象') }
    } catch {
        return @{ Ok = $false; ProcessId = 0; Method = ''
                  Error = ('Start-Process 失败（' + $firstError + '）；cmd.exe 包装也失败（' + $_.Exception.Message + '）') }
    }
}


# ============================================================ 日志

function Show-LogTail {
    <# 启动失败时把日志尾部打出来，避免用户只能看到「启动失败」四个字。#>
    param([Parameter(Mandatory = $true)][string]$Path, [int]$Lines = 20)

    if (-not (Test-Path -LiteralPath $Path)) { return }
    $content = @(Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue)
    if ($content.Count -eq 0) { return }
    Write-Note ('--- ' + (Split-Path -Leaf $Path) + ' 末尾 ' + $content.Count + ' 行 ---')
    foreach ($line in $content) { Write-Host ('      ' + $line) -ForegroundColor DarkGray }
}

# ============================================================ 双实例（public / admin）
# 同一份应用代码起两个进程：public=8848 普通用户只读页，admin=8849 管理后台。
# 两个实例共用后端目录与数据库，但端口 / PID 文件 / 日志 / ACCESS_MODE 各自独立。

function Get-InstanceName {
    <# 归一化实例名：空值按 public，未知值一律按 public（保守，避免误配端口）。#>
    param([string]$Instance = 'public')
    if ([string]::IsNullOrWhiteSpace($Instance)) { return 'public' }
    $name = $Instance.Trim().ToLowerInvariant()
    if ($name -ne 'admin' -and $name -ne 'public') { return 'public' }
    return $name
}

function New-InstancePaths {
    <# 在通用路径基础上，按实例派生独立的 PID 文件与日志路径。#>
    param(
        [Parameter(Mandatory = $true)][string]$ScriptRoot,
        [string]$Instance = 'public'
    )
    $paths = New-ProjectPaths -ScriptRoot $ScriptRoot
    $name = Get-InstanceName -Instance $Instance
    if ($name -eq 'admin') {
        $paths.PidFile = Join-Path $paths.RunDir 'admin.pid'
        $paths.OutLog  = Join-Path $paths.LogDir 'admin.out.log'
        $paths.ErrLog  = Join-Path $paths.LogDir 'admin.err.log'
    }
    $paths.Instance = $name
    return $paths
}

function Get-InstanceConfig {
    <#
    .SYNOPSIS
        在通用配置基础上，按实例派生端口、健康探针与 ACCESS_MODE。
    .DESCRIPTION
        public 实例沿用 .env 的 PORT（默认 8848）；admin 实例用 ADMIN_PORT（默认 8849），
        且强制与 public 端口不同，防止误配成同端口导致启动失败。
    #>
    param(
        [Parameter(Mandatory = $true)][hashtable]$Paths,
        [Parameter(Mandatory = $true)][hashtable]$Config,
        [string]$Instance = 'public'
    )
    $name = Get-InstanceName -Instance $Instance
    $port = [int]$Config.Port
    if ($name -eq 'admin') {
        $fileEnv = Read-DotEnvFile -Path $Paths.EnvFile
        if ($fileEnv.ContainsKey('ADMIN_PORT') -and $fileEnv['ADMIN_PORT'] -ne '') {
            $port = [int]$fileEnv['ADMIN_PORT']
        }
        if ($env:AFFIN_ADMIN_PORT) { $port = [int]$env:AFFIN_ADMIN_PORT }
        if ($port -eq [int]$Config.Port) { $port = 8849 }
    }

    $probeHost = [string]$Config.ProbeHost
    return @{
        BindHost      = $Config.BindHost
        Port          = $port
        ProbeHost     = $probeHost
        ProviderChain = $Config.ProviderChain
        LogLevel      = $Config.LogLevel
        EnvFileUsed   = $Config.EnvFileUsed
        HealthUrl     = "http://$probeHost`:$port/api/v1/health"
        BaseUrl       = "http://$probeHost`:$port/"
        AccessMode    = $(if ($name -eq 'admin') { 'admin' } else { 'public' })
        Instance      = $name
    }
}
