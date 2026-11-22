#Requires -Version 5.1
<#
.SYNOPSIS
    AI 金融数据工具 —— 后端服务一键启动（带后台状态检测与安全判定）。

.DESCRIPTION
    启动前先查清后台现状，再决定「启动 / 复用 / 清理僵死实例 / 拒绝」，四种结果互斥：

      端口空闲、无本服务进程          -> 正常启动
      端口已被本服务占用 + 健康检查通过 -> 判定为已在运行：不重复启动、不结束任何进程（幂等）
      端口已被本服务占用 + 健康检查失败 -> 判定为僵死实例：结束它后重新启动
      端口被「非本服务」进程占用       -> 拒绝启动，一个进程都不碰（退出码 2）

    「非本服务」的识别依据是进程命令行必须同时命中 uvicorn 与 app.main（见 service-common.ps1）。
    宁可拒绝执行，也不误杀别的程序。

.PARAMETER Action
    start   （默认）按上面的判定表启动服务
    restart 无论是否健康，先结束端口上的本服务实例再启动
    status  只做检测与判定，不做任何改动

.PARAMETER NoBrowser
    启动成功后不自动打开浏览器。

.PARAMETER NoInstall
    找不到可用 Python 环境时，只报错退出，不自动创建 .venv 并安装依赖。

.PARAMETER NoKill
    遇到僵死实例时拒绝结束进程，只报告并退出（退出码 3）。
    用于「不希望脚本碰任何进程」的保守场景。

.PARAMETER Instance
    public （默认）普通用户实例，端口 8848，只读页面
    admin  管理实例，端口 8849，管理登录页与管理接口

.PARAMETER WaitSeconds
    启动后等待健康检查通过的最长秒数，默认 60。

.PARAMETER NoPause
    启动器兼容开关，本脚本不使用（它只影响 start.bat 结尾的「按任意键继续」）。
    这里显式接受并忽略：万一启动器没能把它摘干净，也不会因为「找不到参数」而启动失败。

.EXAMPLE
    start.bat
    start.bat restart
    start.bat status
    start.bat -NoBrowser

.NOTES
    作者: WorkBuddy    更新: 2026-09-15
    退出码: 0 成功 / 1 前置条件不满足 / 2 端口被无关进程占用 / 3 启动失败 / 4 未预期错误
    文件编码: UTF-8 with BOM（请勿另存为 ANSI，否则中文提示会乱码）
#>

[CmdletBinding()]
param(
    [ValidateSet('start', 'restart', 'status')]
    [string]$Action = 'start',

    [switch]$NoBrowser,
    [switch]$NoInstall,
    [switch]$NoKill,
    [switch]$NoPause,
    [ValidateSet('public', 'admin')]
    [string]$Instance = 'public',
    [int]$WaitSeconds = 60
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'service-common.ps1')

# ============================================================ 本脚本专用辅助

function Show-AccessInfo {
    <# 打印访问入口与状态文件位置。#>
    param([hashtable]$Config, [hashtable]$Paths)

    Write-Title '访问入口'
    Write-Ok ("工具页面 ：" + $Config.BaseUrl)
    Write-Info ("接口文档 ：http://" + $Config.ProbeHost + ":" + $Config.Port + "/docs")
    Write-Info ("实例 / 模式：" + $Config.Instance + " / " + $Config.AccessMode)
    Write-Info ("健康检查 ：" + $Config.HealthUrl)
    Write-Info ("运行日志 ：" + $Paths.OutLog)
    Write-Info ("错误日志 ：" + $Paths.ErrLog)
    Write-Info ("PID 文件 ：" + $Paths.PidFile)
    Write-Note '停止服务请运行 stop.bat'
}

function Wait-PortReleased {
    <# 等待端口真正释放。结束进程与端口回收之间有短暂延迟，不等待会导致新实例绑定失败。#>
    param([Parameter(Mandatory = $true)][int]$Port, [int]$TimeoutSeconds = 10)

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (@(Get-ListenerPids -Port $Port).Count -eq 0) { return $true }
        Start-Sleep -Milliseconds 300
    }
    return (@(Get-ListenerPids -Port $Port).Count -eq 0)
}

# ============================================================ 主流程

$Paths = New-InstancePaths -ScriptRoot $PSScriptRoot -Instance $Instance
$BaseConfig = Get-ServiceConfig -Paths $Paths
$Config = Get-InstanceConfig -Paths $Paths -Config $BaseConfig -Instance $Instance

try {
    Write-Host ''
    Write-Host '  ============================================================' -ForegroundColor DarkGray
    Write-Host '   AI 金融数据工具 · 后端服务   ' -ForegroundColor White -NoNewline
    Write-Host ("[" + $Action + "]") -ForegroundColor Cyan
    Write-Host '  ============================================================' -ForegroundColor DarkGray
    Write-Info ("项目根目录 ：" + $Paths.Root)
    Write-Info ("后端目录   ：" + $Paths.Backend)
    Write-Info ("监听地址   ：" + $Config.BindHost + ":" + $Config.Port)
    Write-Info ("实例 / 模式：" + $Config.Instance + " / " + $Config.AccessMode)
    Write-Info ("数据源链   ：" + $Config.ProviderChain)
    if ($Config.EnvFileUsed) {
        Write-Info ("配置来源   ：" + $Paths.EnvFile)
    } else {
        Write-Info '配置来源   ：未找到 backend\.env，使用内置默认值（可复制 .env.example 后修改）'
    }

    # ---------------------------------------------------- 检测
    $snapshot = Get-ServiceSnapshot -Paths $Paths -Config $Config
    Write-SnapshotReport -Snapshot $snapshot -Config $Config -PidFilePath $Paths.PidFile

    $svcOnPort = @($snapshot.ServiceListenerPids)
    $foreign = @($snapshot.ForeignListenerPids)
    $runningPid = 0
    if ($svcOnPort.Count -gt 0) { $runningPid = [int]$svcOnPort[0].ProcessId }

    # ---------------------------------------------------- 判定 1：端口被无关进程占用
    if ($foreign.Count -gt 0) {
        Write-Title '判定'
        Write-Decision ("端口 " + $Config.Port + " 被「非本服务」进程占用：拒绝启动，且不会结束任何进程")
        foreach ($p in $foreign) {
            Write-Note ("占用者 PID " + $p.ProcessId + " · " + $p.Name)
            if ($p.CommandLine -ne '') { Write-Note ("命令行: " + $p.CommandLine) }
            if ((Get-SafeProperty -Object $p -Name 'Unknown' -Default $false)) {
                Write-Note '无法读取该进程信息（可能权限不足），按保守策略同样不处理'
            }
        }
        Write-Note '处理建议：'
        Write-Note '  1) 若是你自己认识的程序：改端口即可 —— 在 backend\.env 中设置 PORT=8849'
        Write-Note '  2) 若确认该进程已无用：请手动结束它，再运行本脚本（脚本不替你决定）'
        Write-Host ''
        Write-Err '未启动（退出码 2）'
        exit $script:ExitPortConflict
    }

    # ---------------------------------------------------- 只检测（status）
    if ($Action -eq 'status') {
        Write-Title '判定'
        if ($runningPid -gt 0 -and $snapshot.Health.Ok) {
            Write-Decision ("服务正在运行且健康（PID " + $runningPid + "），无需启动，也无需结束任何进程")
        } elseif ($runningPid -gt 0) {
            Write-Decision ("端口被本服务占用（PID " + $runningPid + "）但健康检查失败：属僵死实例，运行 start.bat 会自动清理")
        } else {
            Write-Decision '本服务未运行，运行 start.bat 即可启动'
        }
        Write-Host ''
        Write-Ok '仅检测，未做任何改动（退出码 0）'
        exit $script:ExitOk
    }

    # ---------------------------------------------------- 判定 2：本服务已在端口上
    if ($runningPid -gt 0) {
        if ($Action -ne 'restart' -and $snapshot.Health.Ok) {
            # 幂等：已在运行且健康 -> 不重复启动，也不结束进程
            Write-Title '判定'
            Write-Decision ("服务已在运行且健康（PID " + $runningPid + "）：本次不启动新实例，也不结束任何进程")

            if ($null -eq $snapshot.PidFile -or $snapshot.PidFile.ProcessId -ne $runningPid) {
                Write-ServicePidFile -Path $Paths.PidFile -TargetPid $runningPid -BindHost $Config.BindHost `
                    -Port $Config.Port -Origin 'discovered'
                Write-Info '已补写 PID 文件（该实例不是本脚本启动的，仅登记以便后续停止）'
            }

            Show-AccessInfo -Config $Config -Paths $Paths
            Write-Host ''
            Write-Ok '无需操作（退出码 0）'
            exit $script:ExitOk
        }

        $reason = '健康检查失败，判定为僵死实例'
        if ($Action -eq 'restart') { $reason = '按 restart 要求，先结束现有实例' }
        if ($snapshot.Health.Ok -and $Action -eq 'restart') { $reason = '按 restart 要求，先结束健康的现有实例' }

        Write-Title '判定'
        Write-Decision ("需要结束进程 PID " + $runningPid + "：" + $reason)
        if ($Action -ne 'restart') { Write-Note ("健康检查未通过原因：" + $snapshot.Health.Reason) }

        if ($NoKill) {
            Write-Warn '已指定 -NoKill：拒绝结束任何进程，本次不启动'
            Write-Note '请先运行 stop.bat 停止服务，再运行 start.bat'
            Write-Host ''
            Write-Err '未启动（退出码 3）'
            exit $script:ExitStartFailed
        }

        Write-Info ("结束进程 PID " + $runningPid + " ...")
        $killResult = Stop-ServiceProcessTree -TargetPid $runningPid
        if (-not $killResult.Stopped) {
            Write-Err ("结束失败，进程仍存活（方式 " + $killResult.Method + "）。可能存在权限限制")
            Write-Note '请以管理员身份重试，或手动用任务管理器结束该进程'
            exit $script:ExitUnexpected
        }
        if ($killResult.AlreadyGone) {
            Write-Info '该进程已自行退出'
        } else {
            Write-Ok ("已结束（方式 " + $killResult.Method + "）")
        }

        if (-not (Wait-PortReleased -Port $Config.Port)) {
            Write-Err ("端口 " + $Config.Port + " 在 10 秒内未释放，可能被其它进程接管，已中止启动")
            exit $script:ExitUnexpected
        }
        Write-Ok ("端口 " + $Config.Port + " 已释放")
    }

    # ---------------------------------------------------- 清理陈旧 PID 文件
    if ($null -ne $snapshot.PidFile) {
        $consistency = Test-PidFileConsistent -PidFileEntry $snapshot.PidFile
        if (-not $consistency.Usable) {
            Write-Info ("PID 文件不可信，予以清理：" + $consistency.Reason)
            Remove-ServicePidFile -Path $Paths.PidFile | Out-Null
        }
    }

    # ---------------------------------------------------- 准备解释器
    Write-Title '准备运行环境'
    # 被跳过的解释器由 Resolve-PythonInterpreter 就地播报，这里不再事后补印
    $python = Resolve-PythonInterpreter -Paths $Paths -NoInstall:$NoInstall

    if (-not $python.Ok) {
        Write-Err ("无法启动：" + $python.Reason)
        exit $script:ExitPrecondition
    }
    Write-Ok ("Python 解释器：" + $python.Path)
    Write-Note ("来源：" + $python.Source)

    # ---- 预检：导入应用模块，提前暴露依赖缺失或配置错误，避免拉起了又立刻死
    Write-Info '预检：导入应用模块（提前暴露依赖/配置问题）'
    $env:PYTHONPATH = $Paths.Backend
    $probe = Invoke-PythonProbe -PythonPath $python.Path `
        -Arguments @('-c', 'import app.main; print(''APP-OK'')') -WorkingDirectory $Paths.Backend
    $probeOk = ($probe.Ok -and $probe.Text -match 'APP-OK')

    if (-not $probeOk) {
        Write-Err '应用模块导入失败，已中止启动（不会留下半死不活的进程）'
        # 只印尾部：真正的报错在栈底，前面几十行是 import 链路，刷屏反而看不见重点
        $probeLines = @($probe.Text -split "`n" | Where-Object { $_.Trim() -ne '' })
        foreach ($line in ($probeLines | Select-Object -Last 12)) { Write-Note ([string]$line).Trim() }
        if ($probeLines.Count -gt 12) { Write-Note ('（已省略前 ' + ($probeLines.Count - 12) + ' 行）') }
        Write-Note '常见原因：依赖未安装完整、backend\.env 配置值非法、Python 版本过低（需 3.11+）'
        exit $script:ExitPrecondition
    }
    Write-Ok ('应用模块导入通过（Python ' + $python.Version + '）')

    # ---------------------------------------------------- 启动
    foreach ($dir in @($Paths.LogDir, $Paths.RunDir)) {
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    }

    Write-Title '启动服务'
    $env:PYTHONPATH = $Paths.Backend
    # 注入运行模式：应用据此选择首页、挂载管理接口、强制端口权限。
    $env:ACCESS_MODE = $Config.AccessMode
    $uvicornArgs = @(
        '-m', 'uvicorn', 'app.main:app',
        '--host', $Config.BindHost,
        '--port', ([string]$Config.Port),
        '--log-level', $Config.LogLevel
    )
    Write-Info ("命令：" + $python.Path + " " + ($uvicornArgs -join ' '))

    $launch = Start-BackendProcess -PythonPath $python.Path -Arguments $uvicornArgs `
        -WorkingDirectory $Paths.Backend -OutLog $Paths.OutLog -ErrLog $Paths.ErrLog
    if (-not $launch.Ok) {
        Write-Err ('拉起进程失败：' + $launch.Error)
        exit $script:ExitStartFailed
    }

    $newPid = [int]$launch.ProcessId
    Write-Info ("已拉起进程 PID " + $newPid + "（方式 " + $launch.Method + "），等待健康检查（最长 " + $WaitSeconds + " 秒）...")

    # ---- 等待健康检查；同时盯住进程是否提前退出
    $health = $null
    $died = $false
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 700
        if (-not (Test-ProcessAlive -TargetPid $newPid)) { $died = $true; break }
        $health = Get-ServiceHealth -Url $Config.HealthUrl -TimeoutSeconds 3
        if ($health.Ok) { break }
    }

    if ($died) {
        Write-Err ("进程 PID " + $newPid + " 启动后立即退出")
        Show-LogTail -Path $Paths.ErrLog
        Show-LogTail -Path $Paths.OutLog
        Remove-ServicePidFile -Path $Paths.PidFile | Out-Null
        exit $script:ExitStartFailed
    }

    if ($null -eq $health -or -not $health.Ok) {
        $why = '健康检查超时'
        if ($null -ne $health) { $why = $health.Reason }
        Write-Err ("启动后 " + $WaitSeconds + " 秒内未通过健康检查：" + $why)
        Show-LogTail -Path $Paths.ErrLog
        Write-Warn ("进程 PID " + $newPid + " 仍在运行，可运行 stop.bat 结束它")
        Write-ServicePidFile -Path $Paths.PidFile -TargetPid $newPid -BindHost $Config.BindHost `
            -Port $Config.Port -PythonPath $python.Path -Origin 'script'
        exit $script:ExitStartFailed
    }

    Write-Ok ("健康检查通过（PID " + $newPid + "）")
    Write-Note ("数据库 " + $health.Database + " · 数据源 " + (@($health.Providers) -join ', '))

    # PID 文件登记「真正监听端口的那个进程」，而不是我们拉起的那一层：
    # venv 的 python.exe 会派生真实解释器，cmd.exe 包装又多一层，只有端口占用者
    # 才和 stop.bat 的判断口径一致，用户按 PID 文件去核对也不会找错人。
    $listenerPid = Find-ServiceListenerPid -Port $Config.Port
    if ($listenerPid -gt 0 -and $listenerPid -ne $newPid) {
        Write-Note ("监听端口 " + $Config.Port + " 的是 PID " + $listenerPid + "，PID 文件按它登记")
        $newPid = $listenerPid
    }

    Write-ServicePidFile -Path $Paths.PidFile -TargetPid $newPid -BindHost $Config.BindHost `
        -Port $Config.Port -PythonPath $python.Path -Origin 'script'

    Show-AccessInfo -Config $Config -Paths $Paths

    if (-not $NoBrowser) {
        try {
            Start-Process $Config.BaseUrl | Out-Null
            Write-Info '已在默认浏览器打开工具页面'
        } catch {
            Write-Warn '自动打开浏览器失败，请手动访问上面的地址'
        }
    }

    Write-Host ''
    Write-Ok '启动完成（退出码 0）'
    exit $script:ExitOk
} catch {
    Write-Host ''
    Write-Err ("未预期错误：" + $_.Exception.Message)
    Write-Note ('位置：' + $_.InvocationInfo.PositionMessage.Trim())
    exit $script:ExitUnexpected
}
