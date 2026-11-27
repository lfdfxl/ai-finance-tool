#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 后端服务停止（Linux / macOS）
#
#  停止前先查清「后台有哪些进程属于本服务」，再决定「停止 / 无需停止 / 拒绝」：
#
#    端口被本服务占用              -> 结束该进程（含其子进程）
#    本服务进程跑在其它端口上       -> 一并结束（--port-only 可只处理配置端口）
#    端口被「非本服务」进程占用     -> 绝不结束它，只提示并返回退出码 2
#    本服务未运行                  -> 不做任何改动，清理陈旧 PID 文件后返回 0
#
#  安全设计（两条不可放宽）：
#    1. 结束进程前，对每个 PID 再取一次命令行复核身份 —— 从「检测」到「动手」
#       之间存在时间差，PID 可能已被系统复用。
#    2. PID 文件只作辅助线索，必须独立通过命令行复核才允许作为目标。
#
#  用法：
#    ./scripts/stop-service.sh                      # 停止 public
#    ./scripts/stop-service.sh --instance admin
#    ./scripts/stop-service.sh status --instance public
#    ./scripts/stop-service.sh --port-only
#
#  退出码：0 已停止或本就没运行 / 2 端口被无关进程占用（拒绝碰它）/ 4 有进程未能结束
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=scripts/service-common.sh
. "$SCRIPT_DIR/service-common.sh"

ACTION="stop"
INSTANCE_ARG="public"
PORT_ONLY=0
KEEP_PID_FILE=0
WAIT_SECONDS=4

usage() {
    sed -n '2,25p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        stop|status)      ACTION="$1" ;;
        --instance|-i)    INSTANCE_ARG="${2:-}"; shift ;;
        --port-only)      PORT_ONLY=1 ;;
        --keep-pid-file)  KEEP_PID_FILE=1 ;;
        --wait)           WAIT_SECONDS="${2:-4}"; shift ;;
        -h|--help)        usage; exit "$EXIT_OK" ;;
        *)                write_err "未知参数：$1"; usage; exit "$EXIT_UNEXPECTED" ;;
    esac
    shift
done

resolve_paths
apply_instance_paths "$INSTANCE_ARG"
load_base_config
apply_instance_config "$INSTANCE"

printf '\n  %s============================================================%s\n' "$C_GRAY" "$C_RESET"
printf '   AI 金融数据工具 · 后端服务   %s[%s]%s\n' "$C_CYAN" "$ACTION" "$C_RESET"
printf '  %s============================================================%s\n' "$C_GRAY" "$C_RESET"
write_info "项目根目录 ：$ROOT"
write_info "监听地址   ：$BIND_HOST:$PORT"
write_info "实例       ：$INSTANCE"
if [ "$PORT_ONLY" = "1" ]; then
    write_info "处理范围   ：仅配置端口"
else
    write_info "处理范围   ：所有本服务进程（含其它端口）"
fi

# ---------------------------------------------------------------- 检测
take_snapshot
print_snapshot

# ---------------------------------------------------------------- 汇总待处理目标
TARGETS=""
for pid in $SVC_LISTENERS; do TARGETS="$TARGETS $pid"; done

if [ "$PORT_ONLY" != "1" ]; then
    for pid in $SERVICE_PIDS; do TARGETS="$TARGETS $pid"; done
fi

# PID 文件：必须独立通过身份复核才接纳
PID_FILE_USABLE=0
if pid_file_usable "$PID_FILE"; then
    PID_FILE_USABLE=1
    TARGETS="$TARGETS $(read_pid_file "$PID_FILE")"
fi
TARGETS=$(printf '%s\n' $TARGETS | grep -E '^[0-9]+$' | sort -u)
TARGET_COUNT=$(printf '%s\n' $TARGETS | grep -cE '^[0-9]+$' || true)

# ---------------------------------------------------------------- 只检测
if [ "$ACTION" = "status" ]; then
    write_title "判定"
    if [ "${TARGET_COUNT:-0}" -gt 0 ]; then
        write_decision "发现 $TARGET_COUNT 个本服务进程，运行 stop 可将其结束"
    else
        write_decision "未发现本服务进程，无需停止"
    fi
    if [ -n "$(printf '%s' "$FOREIGN_LISTENERS" | tr -d '[:space:]')" ]; then
        write_decision "端口 $PORT 被非本服务进程占用，stop 不会结束它"
    fi
    printf '\n'
    write_ok "仅检测，未做任何改动（退出码 0）"
    exit "$EXIT_OK"
fi

# ---------------------------------------------------------------- 判定 1：无需停止
if [ "${TARGET_COUNT:-0}" -eq 0 ]; then
    write_title "判定"
    if [ -n "$(printf '%s' "$FOREIGN_LISTENERS" | tr -d '[:space:]')" ]; then
        write_decision "未发现本服务进程；端口 $PORT 被「非本服务」进程占用，不会结束它"
        for pid in $FOREIGN_LISTENERS; do
            write_note "占用者 PID $pid · $(proc_cmdline "$pid" | cut -c1-120)"
        done
        write_note "如需使用本端口，请改端口（backend/.env 中设置 PORT）或自行处理该程序"
        printf '\n'
        write_warn "无需停止本服务（退出码 2，端口仍被占用）"
        exit "$EXIT_PORT_CONFLICT"
    fi

    write_decision "未发现本服务进程，无需停止，也不会结束任何进程"
    if [ -f "$PID_FILE" ]; then
        write_info "清理陈旧的 PID 文件"
        remove_pid_file "$PID_FILE"
    fi
    printf '\n'
    write_ok "已停止（本就未运行，退出码 0）"
    exit "$EXIT_OK"
fi

# ---------------------------------------------------------------- 判定 2：停止
write_title "判定"
write_decision "将结束 $TARGET_COUNT 个确认为本服务的进程"

if [ -n "$(printf '%s' "$FOREIGN_LISTENERS" | tr -d '[:space:]')" ]; then
    write_warn "注意：端口 $PORT 另被非本服务进程占用，该进程不在本次处理范围内"
    for pid in $FOREIGN_LISTENERS; do
        write_note "将跳过 PID $pid"
    done
fi

FAILED=""
for pid in $TARGETS; do
    [ -n "$pid" ] || continue

    # ---- 关键安全步骤：动手前用最新信息复核身份，防御 PID 复用
    if ! proc_alive "$pid"; then
        write_info "PID $pid 已自行退出，跳过"
        continue
    fi
    if ! is_service_cmdline "$(proc_cmdline "$pid")"; then
        write_warn "PID $pid 现在已是其它程序，跳过，不结束"
        continue
    fi

    DECLARED=$(declared_port "$(proc_cmdline "$pid")") || true
    if [ -n "$DECLARED" ]; then
        write_info "结束 PID $pid（端口 $DECLARED）..."
    else
        write_info "结束 PID $pid ..."
    fi

    stop_service_process "$pid" "$WAIT_SECONDS"
    case $? in
        0) write_ok "已结束 PID $pid" ;;
        2) write_info "PID $pid 已自行退出" ;;
        *) write_err "未能结束 PID $pid（可能需更高权限）"
           FAILED="$FAILED $pid" ;;
    esac
done

# ---------------------------------------------------------------- 复核
write_title "复核"
take_snapshot

REMAINING="$SERVICE_PIDS"
if [ "$PORT_ONLY" = "1" ]; then
    # 仅按本实例端口判定残留：其它端口的实例不在本次处理范围
    FILTERED=""
    for pid in $REMAINING; do
        DECLARED=$(declared_port "$(proc_cmdline "$pid")") || true
        if [ -n "$DECLARED" ] && [ "$DECLARED" != "$PORT" ]; then
            write_info "其它实例 PID $pid（端口 $DECLARED），不在本次处理范围"
            continue
        fi
        FILTERED="$FILTERED $pid"
    done
    REMAINING="$FILTERED"
fi

if [ -z "$(printf '%s' "$REMAINING" | tr -d '[:space:]')" ]; then
    write_ok "已无本服务进程残留"
else
    for pid in $REMAINING; do
        write_err "仍存在本服务进程 PID $pid（可能需更高权限）"
    done
fi

if [ "$HEALTH_OK" = "1" ]; then
    write_warn "健康检查仍可访问，服务可能尚未完全退出"
else
    write_ok "健康检查不再响应"
fi

if [ -z "$(printf '%s' "$FOREIGN_LISTENERS" | tr -d '[:space:]')" ]; then
    write_ok "端口 $PORT 已无监听（或已释放）"
else
    write_warn "端口 $PORT 仍被非本服务进程占用（不在处理范围）"
fi

if [ "$KEEP_PID_FILE" = "1" ]; then
    write_info "按 --keep-pid-file 要求保留 PID 文件"
elif [ -f "$PID_FILE" ]; then
    remove_pid_file "$PID_FILE"
    write_info "已删除 PID 文件"
fi

printf '\n'
if [ -n "$(printf '%s' "$FAILED" | tr -d '[:space:]')" ]; then
    write_err "停止未完全成功，未结束进程：$(printf '%s ' $FAILED)（退出码 4）"
    write_note "建议用有权限的账号（如 sudo）重新运行"
    exit "$EXIT_UNEXPECTED"
fi
if [ -n "$(printf '%s' "$FOREIGN_LISTENERS" | tr -d '[:space:]')" ]; then
    write_warn "本服务已停止，但配置端口仍被其它程序占用（退出码 2）"
    exit "$EXIT_PORT_CONFLICT"
fi

write_ok "停止完成（退出码 0）"
exit "$EXIT_OK"
