#Requires -Version 5.1
<#
.SYNOPSIS
    AI 金融数据工具 —— 后端服务一键停止（带后台状态检测与安全判定）。

.DESCRIPTION
    停止前先查清「后台有哪些进程属于本服务」，再决定「停止 / 无需停止 / 拒绝并提示」：

      端口被本服务占用                -> 结束该进程（含其子进程）
      本服务进程跑在其它端口上         -> 一并结束（可用 -PortOnly 只处理配置端口）
      端口被「非本服务」进程占用       -> 绝不结束它，只提示并返回退出码 2
      本服务未运行                    -> 不做任何改动，清理陈旧 PID 文件后返回 0

    安全设计（两条不可放宽的约束）：
      1. 结束进程前，对每个 PID 再取一次命令行复核身份。
         从「检测」到「动手」之间存在时间差，PID 可能已被系统复用；
         复核成本极低，但能避免杀掉不相关的程序。
      2. PID 文件只作辅助线索。文件里的 PID 必须独立通过命令行复核才允许作为目标。

.PARAMETER Action
    stop   （默认）按上面的判定表停止服务
    status  只做检测与判定，不做任何改动

.PARAMETER PortOnly
    只处理监听配置端口的实例，不动跑在其它端口上的本服务进程。

.PARAMETER KeepPidFile
    停止后保留 PID 文件（默认会删除，避免留下误导性的状态文件）。

.PARAMETER Instance
    public （默认）普通用户实例，端口 8848
    admin  管理实例，端口 8849

.PARAMETER WaitSeconds
    单个进程结束的等待上限（秒），超时后升级为强制结束整棵进程树。

.PARAMETER NoPause
    启动器兼容开关，本脚本不使用（它只影响 stop.bat 结尾的「按任意键继续」）。
    这里显式接受并忽略：万一启动器没能把它摘干净，也不会因为「找不到参数」而停止失败。

.EXAMPLE
    stop.bat
    stop.bat status
    stop.bat -PortOnly

.NOTES
    作者: WorkBuddy    更新: 2026-09-15
    退出码: 0 已停止或本就没运行 / 2 端口被无关进程占用（拒绝碰它）/ 4 有进程未能结束
    文件编码: UTF-8 with BOM（请勿另存为 ANSI，否则中文提示会乱码）
#>

[CmdletBinding()]
param(
    [ValidateSet('stop', 'status')]
    [string]$Action = 'stop',

    [switch]$PortOnly,
    [switch]$KeepPidFile,
    [switch]$NoPause,
    [ValidateSet('public', 'admin')]
    [string]$Instance = 'public',
    [int]$WaitSeconds = 4
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'service-common.ps1')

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
    Write-Info ("监听地址   ：" + $Config.BindHost + ":" + $Config.Port)
    Write-Info ("实例       ：" + $Config.Instance)
    Write-Info ("处理范围   ：" + $(if ($PortOnly) { '仅配置端口' } else { '所有本服务进程（含其它端口）' }))

    # ---------------------------------------------------- 检测
    $snapshot = Get-ServiceSnapshot -Paths $Paths -Config $Config
    Write-SnapshotReport -Snapshot $snapshot -Config $Config -PidFilePath $Paths.PidFile

    $svcOnPort = @($snapshot.ServiceListenerPids)
    $foreign = @($snapshot.ForeignListenerPids)

    # ---------------------------------------------------- 汇总待处理目标
    # 目标来源一：配置端口上确认为本服务的监听进程
    $targets = New-Object System.Collections.ArrayList
    foreach ($p in $svcOnPort) { [void]$targets.Add($p) }

    # 目标来源二：全盘扫描到的本服务进程（覆盖手工跑在其它端口的遗留实例）
    if (-not $PortOnly) {
        foreach ($p in @($snapshot.ServiceProcesses)) {
            $exists = $false
            foreach ($t in $targets) { if ($t.ProcessId -eq $p.ProcessId) { $exists = $true; break } }
            if (-not $exists) { [void]$targets.Add($p) }
        }
    }

    # 目标来源三：PID 文件 —— 必须独立通过身份复核才接纳，否则只清理文件
    $pidFileUsable = $false
    if ($null -ne $snapshot.PidFile) {
        $consistency = Test-PidFileConsistent -PidFileEntry $snapshot.PidFile
        if ($consistency.Usable) {
            $pidFileUsable = $true
            $exists = $false
            foreach ($t in $targets) { if ($t.ProcessId -eq $snapshot.PidFile.ProcessId) { $exists = $true; break } }
            if (-not $exists) { [void]$targets.Add($consistency.Record) }
        }
    }

    # ---------------------------------------------------- 只检测（status）
    if ($Action -eq 'status') {
        Write-Title '判定'
        if ($targets.Count -gt 0) {
            Write-Decision ("发现 " + $targets.Count + " 个本服务进程，运行 stop.bat 可将其结束")
        } else {
            Write-Decision '未发现本服务进程，无需停止'
        }
        if ($foreign.Count -gt 0) {
            Write-Decision ("端口 " + $Config.Port + " 被非本服务进程占用，stop.bat 不会结束它")
        }
        Write-Host ''
        Write-Ok '仅检测，未做任何改动（退出码 0）'
        exit $script:ExitOk
    }

    # ---------------------------------------------------- 判定 1：无需停止
    if ($targets.Count -eq 0) {
        Write-Title '判定'
        if ($foreign.Count -gt 0) {
            Write-Decision ("未发现本服务进程；端口 " + $Config.Port + " 被「非本服务」进程占用，不会结束它")
            foreach ($p in $foreign) {
                Write-Note ("占用者 PID " + $p.ProcessId + " · " + $p.Name)
                if ($p.CommandLine -ne '') { Write-Note ("命令行: " + $p.CommandLine) }
            }
            Write-Note '如需使用本端口，请改端口（backend\.env 中设置 PORT）或自行处理该程序'
            Write-Host ''
            Write-Warn '无需停止本服务（退出码 2，端口仍被占用）'
            exit $script:ExitPortConflict
        }

        Write-Decision '未发现本服务进程，无需停止，也不会结束任何进程'
        if ($null -ne $snapshot.PidFile) {
            Write-Info '清理陈旧的 PID 文件'
            Remove-ServicePidFile -Path $Paths.PidFile | Out-Null
        }
        Write-Host ''
        Write-Ok '已停止（本就未运行，退出码 0）'
        exit $script:ExitOk
    }

    # ---------------------------------------------------- 判定 2：停止
    Write-Title '判定'
    Write-Decision ("将结束 " + $targets.Count + " 个确认为本服务的进程")

    if ($foreign.Count -gt 0) {
        Write-Warn ("注意：端口 " + $Config.Port + " 另被非本服务进程占用，该进程不在本次处理范围内")
        foreach ($p in $foreign) {
            Write-Note ("将跳过 PID " + $p.ProcessId + " · " + $p.Name)
        }
    }

    $failed = New-Object System.Collections.ArrayList
    foreach ($t in $targets) {
        $targetPid = [int]$t.ProcessId
        $declared = Get-DeclaredPort -CommandLine $t.CommandLine

        # ---- 关键安全步骤：动手前用最新信息复核身份，防御 PID 复用
        $fresh = Get-ProcessRecord -TargetPid $targetPid
        if ($null -eq $fresh) {
            Write-Info ("PID " + $targetPid + " 已自行退出，跳过")
            continue
        }
        if (-not (Test-IsServiceCommandLine -CommandLine $fresh.CommandLine)) {
            Write-Warn ("PID " + $targetPid + " 现在已是其它程序（" + $fresh.Name + "），跳过，不结束")
            continue
        }

        $label = "PID " + $targetPid
        if ($declared) { $label += "（端口 " + $declared + "）" }
        Write-Info ("结束 " + $label + " ...")

        $result = Stop-ServiceProcessTree -TargetPid $targetPid -GracefulWaitSeconds $WaitSeconds
        if ($result.AlreadyGone) {
            Write-Info ("PID " + $targetPid + " 已自行退出")
        } elseif ($result.Stopped) {
            Write-Ok ("已结束 PID " + $targetPid + "（方式 " + $result.Method + "）")
        } else {
            Write-Err ("未能结束 PID " + $targetPid + "（方式 " + $result.Method + "）")
            [void]$failed.Add($targetPid)
        }
    }

    # ---------------------------------------------------- 复核最终状态
    Write-Title '复核'
    $after = Get-ServiceSnapshot -Paths $Paths -Config $Config -HealthTimeoutSeconds 2

    $remaining = @($after.ServiceProcesses)
    if ($PortOnly) {
        # 仅按本实例端口判定残留：其它端口的实例不在本次处理范围，
        # 不能误报成"停止失败/需管理员权限"。
        $outScope = @($remaining | Where-Object {
            $declared = Get-DeclaredPort -CommandLine $_.CommandLine
            ($null -ne $declared) -and ([int]$declared -ne [int]$Config.Port)
        })
        foreach ($p in $outScope) {
            $declared = Get-DeclaredPort -CommandLine $p.CommandLine
            Write-Info ("其它实例 PID " + $p.ProcessId + "（端口 " + $declared + "），不在本次处理范围")
        }
        $remaining = @($remaining | Where-Object {
            $declared = Get-DeclaredPort -CommandLine $_.CommandLine
            ($null -eq $declared) -or ([int]$declared -eq [int]$Config.Port)
        })
    }
    if ($remaining.Count -eq 0) {
        Write-Ok '已无本服务进程残留'
    } else {
        foreach ($p in $remaining) {
            Write-Err ("仍存在本服务进程 PID " + $p.ProcessId + "（可能需管理员权限）")
        }
    }

    if ($after.Health.Ok) {
        Write-Warn '健康检查仍可访问，服务可能尚未完全退出'
    } else {
        Write-Ok '健康检查不再响应'
    }

    $finalForeign = @($after.ForeignListenerPids)
    if ($finalForeign.Count -eq 0) {
        Write-Ok ("端口 " + $Config.Port + " 已无监听（或已释放）")
    } else {
        Write-Warn ("端口 " + $Config.Port + " 仍被非本服务进程占用（不在处理范围）")
    }

    if (-not $KeepPidFile) {
        if (Remove-ServicePidFile -Path $Paths.PidFile) { Write-Info '已删除 PID 文件' }
    } else {
        Write-Info '按 -KeepPidFile 要求保留 PID 文件'
    }

    Write-Host ''
    if ($failed.Count -gt 0) {
        Write-Err ("停止未完全成功，未结束进程：" + (@($failed) -join ', ') + "（退出码 4）")
        Write-Note '建议以管理员身份重新运行 stop.bat'
        exit $script:ExitUnexpected
    }
    if ($finalForeign.Count -gt 0) {
        Write-Warn '本服务已停止，但配置端口仍被其它程序占用（退出码 2）'
        exit $script:ExitPortConflict
    }

    Write-Ok '停止完成（退出码 0）'
    exit $script:ExitOk
} catch {
    Write-Host ''
    Write-Err ("未预期错误：" + $_.Exception.Message)
    Write-Note ('位置：' + $_.InvocationInfo.PositionMessage.Trim())
    exit $script:ExitUnexpected
}
