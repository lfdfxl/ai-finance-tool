#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 进程看护（无 systemd 环境用）
#
#  优先用 systemd（见 deploy/systemd/ 与 scripts/install-systemd.sh）：
#  开机自启、崩溃重启、日志轮转都由系统负责，比自写循环可靠。
#  本脚本用于没有 systemd 的场景：容器、精简发行版、或不想动系统配置的临时部署。
#
#  它做四件事：
#    1. 前台拉起 serve.sh（exec uvicorn）
#    2. 进程退出就重启，带退避（连续失败 3s→6s→12s→30s 封顶；
#       稳定运行超过 60 秒则重置退避）
#    3. 收到 SIGTERM/SIGINT 时先停子进程再退出，不留孤儿
#    4. 把每次退出码与重启原因写进 logs/daemon-<instance>.log
#
#  用法：
#    ./scripts/daemon.sh start  --instance public   # 后台启动看护进程
#    ./scripts/daemon.sh stop   --instance public   # 停止看护与子进程
#    ./scripts/daemon.sh status --instance public   # 查看看护状态
#    ./scripts/daemon.sh run    --instance public   # 前台运行（调试用）
#
#  退出码：0 成功 / 1 前置条件 / 3 启动失败
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=scripts/service-common.sh
. "$SCRIPT_DIR/service-common.sh"

MAX_BACKOFF=30
MIN_BACKOFF=3
STABLE_SECONDS=60

CMD="status"
INSTANCE_ARG="public"
while [ $# -gt 0 ]; do
    case "$1" in
        start|stop|status|run) CMD="$1" ;;
        --instance|-i)         INSTANCE_ARG="${2:-public}"; shift ;;
        -h|--help)             sed -n '2,27p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)                     echo "[X] 未知参数：$1" >&2; exit 1 ;;
    esac
    shift
done

resolve_paths
apply_instance_paths "$INSTANCE_ARG"
DAEMON_PID_FILE="$RUN_DIR/daemon-$INSTANCE.pid"
DAEMON_LOG="$LOG_DIR/daemon-$INSTANCE.log"

mkdir -p "$RUN_DIR" "$LOG_DIR" 2>/dev/null || true

log_line() {
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >>"$DAEMON_LOG"
}

read_daemon_pid() {
    [ -f "$DAEMON_PID_FILE" ] || return 1
    local pid
    pid=$(head -n1 "$DAEMON_PID_FILE" 2>/dev/null | tr -dc '0-9')
    [ -n "$pid" ] || return 1
    printf '%s' "$pid"
}

daemon_alive() {
    local pid
    pid=$(read_daemon_pid) || return 1
    kill -0 "$pid" 2>/dev/null
}

# ---------------------------------------------------------------- run（前台看护）
cmd_run() {
    local child="" stopping=0 backoff=$MIN_BACKOFF started rc elapsed

    on_signal() {
        stopping=1
        if [ -n "$child" ] && proc_alive "$child"; then
            log_line "收到停止信号，正在结束子进程 $child"
            kill -TERM "$child" 2>/dev/null
        fi
    }
    trap on_signal TERM INT HUP

    printf '%s\n' "$$" > "$DAEMON_PID_FILE"
    log_line "看护启动 instance=$INSTANCE pid=$$"

    while [ "$stopping" -eq 0 ]; do
        started=$(date +%s)
        "$SCRIPT_DIR/serve.sh" --instance "$INSTANCE" >>"$DAEMON_LOG" 2>&1 &
        child=$!
        log_line "已拉起 serve.sh（子进程 $child）"

        wait "$child"
        rc=$?
        child=""

        [ "$stopping" -eq 1 ] && break

        elapsed=$(( $(date +%s) - started ))
        if [ "$elapsed" -ge "$STABLE_SECONDS" ]; then
            backoff=$MIN_BACKOFF
        fi
        log_line "子进程退出 rc=$rc 已运行 ${elapsed}s，${backoff}s 后重启"

        # 可被信号打断的 sleep：直接 sleep 会让 stop 卡住整个退避周期
        sleep "$backoff" &
        wait $! 2>/dev/null || true
        [ "$stopping" -eq 1 ] && break
        # 退避递增（wait 被信号打断时返回非 0，不影响递增逻辑）
        backoff=$(( backoff * 2 ))
        [ "$backoff" -gt "$MAX_BACKOFF" ] && backoff=$MAX_BACKOFF
    done

    rm -f "$DAEMON_PID_FILE" 2>/dev/null
    log_line "看护退出 instance=$INSTANCE"
    exit 0
}

# ---------------------------------------------------------------- start
cmd_start() {
    if daemon_alive; then
        write_warn "看护进程已在运行（PID $(read_daemon_pid)），无需重复启动"
        return "$EXIT_OK"
    fi
    [ -f "$DAEMON_PID_FILE" ] && rm -f "$DAEMON_PID_FILE"

    write_info "后台启动看护进程 instance=$INSTANCE"
    if command -v setsid >/dev/null 2>&1; then
        setsid "$0" run --instance "$INSTANCE" </dev/null >>"$DAEMON_LOG" 2>&1 &
    else
        nohup "$0" run --instance "$INSTANCE" </dev/null >>"$DAEMON_LOG" 2>&1 &
    fi
    disown 2>/dev/null || true

    local i=0
    while [ "$i" -lt 20 ]; do
        sleep 0.3
        daemon_alive && break
        i=$((i + 1))
    done

    if daemon_alive; then
        write_ok "看护进程已启动（PID $(read_daemon_pid)）"
        write_info "看护日志：$DAEMON_LOG"
        write_note "服务本身的输出也写在这个文件里"
        return "$EXIT_OK"
    fi
    write_err "看护进程未能启动，请查看 $DAEMON_LOG"
    return "$EXIT_START_FAILED"
}

# ---------------------------------------------------------------- stop
cmd_stop() {
    local pid i=0
    if daemon_alive; then
        pid=$(read_daemon_pid)
        write_info "停止看护进程 PID $pid ..."
        kill -TERM "$pid" 2>/dev/null
        while [ "$i" -lt 50 ]; do
            sleep 0.3
            kill -0 "$pid" 2>/dev/null || break
            i=$((i + 1))
        done
        if kill -0 "$pid" 2>/dev/null; then
            write_warn "看护进程未在 15 秒内退出，强制结束"
            kill -KILL "$pid" 2>/dev/null
        else
            write_ok "看护进程已退出"
        fi
    else
        write_info "看护进程未运行"
    fi
    rm -f "$DAEMON_PID_FILE" 2>/dev/null

    # 兜底：清理看护留下的服务进程（只结束命令行确认为本服务的）
    write_info "清理残留服务进程 ..."
    "$SCRIPT_DIR/stop-service.sh" --instance "$INSTANCE" --port-only >/dev/null 2>&1
    write_ok "停止完成"
    return "$EXIT_OK"
}

# ---------------------------------------------------------------- status
cmd_status() {
    write_title "看护状态 instance=$INSTANCE"
    if daemon_alive; then
        write_ok "看护进程运行中（PID $(read_daemon_pid)）"
    else
        write_info "看护进程未运行"
    fi
    if [ -f "$DAEMON_LOG" ]; then
        write_info "日志：$DAEMON_LOG"
        write_note "最近记录："
        tail -n 5 "$DAEMON_LOG" 2>/dev/null | while IFS= read -r line; do
            write_note "$line"
        done
    fi
    return "$EXIT_OK"
}

case "$CMD" in
    run)    cmd_run ;;
    start)  cmd_start; exit $? ;;
    stop)   cmd_stop; exit $? ;;
    status) cmd_status; exit $? ;;
esac
