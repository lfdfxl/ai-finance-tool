#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 后端服务启动（Linux / macOS）
#
#  行为与 scripts/start-service.ps1 保持一致，四种结果互斥：
#
#    端口空闲、无本服务进程            -> 正常启动
#    端口被本服务占用 + 健康检查通过    -> 判定为已在运行：不重复启动、不结束任何进程（幂等）
#    端口被本服务占用 + 健康检查失败    -> 判定为僵死实例：结束它后重新启动
#    端口被「非本服务」进程占用         -> 拒绝启动，一个进程都不碰（退出码 2）
#
#  「非本服务」的识别依据是进程命令行必须同时命中 uvicorn 与 app.main。
#  宁可拒绝执行，也不误杀别的程序。
#
#  用法：
#    ./scripts/start-service.sh                      # 启动 public（8848）
#    ./scripts/start-service.sh --instance admin      # 启动 admin（8849）
#    ./scripts/start-service.sh restart --instance public
#    ./scripts/start-service.sh status --instance public
#    ./scripts/start-service.sh --no-install --wait 90
#
#  退出码：0 成功 / 1 前置条件不满足 / 2 端口被无关进程占用 / 3 启动失败 / 4 未预期错误
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=scripts/service-common.sh
. "$SCRIPT_DIR/service-common.sh"

ACTION="start"
INSTANCE_ARG="public"
NO_INSTALL=0
NO_KILL=0
OPEN_BROWSER=0
WAIT_SECONDS=60

usage() {
    sed -n '2,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        start|restart|status) ACTION="$1" ;;
        --instance|-i)        INSTANCE_ARG="${2:-}"; shift ;;
        --no-install)         NO_INSTALL=1 ;;
        --no-kill)            NO_KILL=1 ;;
        --browser)            OPEN_BROWSER=1 ;;
        --wait)               WAIT_SECONDS="${2:-60}"; shift ;;
        -h|--help)            usage; exit "$EXIT_OK" ;;
        *)                    write_err "未知参数：$1"; usage; exit "$EXIT_PRECONDITION" ;;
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
write_info "后端目录   ：$BACKEND"
write_info "监听地址   ：$BIND_HOST:$PORT"
write_info "实例 / 模式：$INSTANCE / $ACCESS_MODE"
write_info "数据源链   ：$PROVIDER_CHAIN"
if [ "$ENV_FILE_USED" = "1" ]; then
    write_info "配置来源   ：$ENV_FILE"
else
    write_info "配置来源   ：未找到 backend/.env，使用内置默认值（可复制 .env.example 后修改）"
fi

# ---------------------------------------------------------------- 检测
take_snapshot
print_snapshot

RUNNING_PID=""
if [ -n "$(printf '%s' "$SVC_LISTENERS" | tr -d '[:space:]')" ]; then
    RUNNING_PID=$(printf '%s\n' $SVC_LISTENERS | head -n1)
fi

# ---------------------------------------------------------------- 判定 1：端口被无关进程占用
if [ -n "$(printf '%s' "$FOREIGN_LISTENERS" | tr -d '[:space:]')" ]; then
    write_title "判定"
    write_decision "端口 $PORT 被「非本服务」进程占用：拒绝启动，且不会结束任何进程"
    for pid in $FOREIGN_LISTENERS; do
        write_note "占用者 PID $pid · $(proc_cmdline "$pid" | cut -c1-120)"
    done
    write_note "处理建议："
    write_note "  1) 若是你自己认识的程序：改端口即可 —— 在 backend/.env 中设置 PORT=$((PORT + 1))"
    write_note "  2) 若确认该进程已无用：请手动结束它，再运行本脚本（脚本不替你决定）"
    printf '\n'
    write_err "未启动（退出码 2）"
    exit "$EXIT_PORT_CONFLICT"
fi

# ---------------------------------------------------------------- 只检测
if [ "$ACTION" = "status" ]; then
    write_title "判定"
    if [ -n "$RUNNING_PID" ] && [ "$HEALTH_OK" = "1" ]; then
        write_decision "服务正在运行且健康（PID $RUNNING_PID），无需启动，也无需结束任何进程"
    elif [ -n "$RUNNING_PID" ]; then
        write_decision "端口被本服务占用（PID $RUNNING_PID）但健康检查失败：属僵死实例，运行 start 会自动清理"
    else
        write_decision "本服务未运行，运行 start 即可启动"
    fi
    printf '\n'
    write_ok "仅检测，未做任何改动（退出码 0）"
    exit "$EXIT_OK"
fi

# ---------------------------------------------------------------- 判定 2：已在端口上运行
if [ -n "$RUNNING_PID" ]; then
    if [ "$ACTION" != "restart" ] && [ "$HEALTH_OK" = "1" ]; then
        write_title "判定"
        write_decision "服务已在运行且健康（PID $RUNNING_PID）：本次不启动新实例，也不结束任何进程"
        if [ "$(read_pid_file "$PID_FILE" 2>/dev/null)" != "$RUNNING_PID" ]; then
            write_pid_file "$PID_FILE" "$RUNNING_PID" "$BIND_HOST" "$PORT" "" "discovered"
            write_info "已补写 PID 文件（该实例不是本脚本启动的，仅登记以便后续停止）"
        fi
        write_title "访问入口"
        write_ok "工具页面 ：$BASE_URL"
        write_info "接口文档 ：http://$PROBE_HOST:$PORT/docs"
        write_info "实例 / 模式：$INSTANCE / $ACCESS_MODE"
        write_info "运行日志 ：$OUT_LOG"
        write_info "错误日志 ：$ERR_LOG"
        write_info "PID 文件 ：$PID_FILE"
        write_note "停止服务请运行 ./stop.sh"
        printf '\n'
        write_ok "无需操作（退出码 0）"
        exit "$EXIT_OK"
    fi

    REASON="健康检查失败，判定为僵死实例"
    [ "$ACTION" = "restart" ] && REASON="按 restart 要求，先结束现有实例"

    write_title "判定"
    write_decision "需要结束进程 PID $RUNNING_PID：$REASON"
    if [ "$ACTION" != "restart" ]; then
        write_note "健康检查未通过：$HEALTH_URL 未返回 code=OK"
    fi

    if [ "$NO_KILL" = "1" ]; then
        write_warn "已指定 --no-kill：拒绝结束任何进程，本次不启动"
        write_note "请先运行 ./stop.sh 停止服务，再运行 ./start.sh"
        printf '\n'
        write_err "未启动（退出码 3）"
        exit "$EXIT_START_FAILED"
    fi

    # 动手前复核身份，防御 PID 复用
    if ! is_service_cmdline "$(proc_cmdline "$RUNNING_PID")"; then
        write_warn "PID $RUNNING_PID 已不是本服务，跳过"
    else
        write_info "结束进程 PID $RUNNING_PID ..."
        stop_service_process "$RUNNING_PID" 4
        case $? in
            0) write_ok "已结束" ;;
            2) write_info "该进程已自行退出" ;;
            *) write_err "结束失败，进程仍存活。可能存在权限限制"
               write_note "请用有权限的账号重试，或手动 kill -9 $RUNNING_PID"
               exit "$EXIT_UNEXPECTED" ;;
        esac
    fi

    if ! wait_port_free "$PORT" 10; then
        write_err "端口 $PORT 在 10 秒内未释放，可能被其它进程接管，已中止启动"
        exit "$EXIT_UNEXPECTED"
    fi
    write_ok "端口 $PORT 已释放"
fi

# ---------------------------------------------------------------- 清理陈旧 PID 文件
if [ -f "$PID_FILE" ] && ! pid_file_usable "$PID_FILE"; then
    write_info "PID 文件不可信（PID 已不存在或已被复用），予以清理"
    remove_pid_file "$PID_FILE"
fi

# ---------------------------------------------------------------- 准备解释器
write_title "准备运行环境"
if ! resolve_python "$NO_INSTALL"; then
    write_err "无法启动：$PY_REASON"
    exit "$EXIT_PRECONDITION"
fi
write_ok "Python 解释器：$PYTHON_BIN"
write_note "来源：$PYTHON_SOURCE"

# ---- 预检：导入应用模块，提前暴露依赖缺失或配置错误
write_info "预检：导入应用模块（提前暴露依赖/配置问题）"
PROBE_OUT=$( cd "$BACKEND" && PYTHONPATH="$BACKEND" "$PYTHON_BIN" -c 'import app.main; print("APP-OK")' 2>&1 )
if ! printf '%s' "$PROBE_OUT" | grep -q 'APP-OK'; then
    write_err "应用模块导入失败，已中止启动（不会留下半死不活的进程）"
    printf '%s\n' "$PROBE_OUT" | tail -n 12 | while IFS= read -r line; do
        [ -n "$line" ] && write_note "$line"
    done
    write_note "常见原因：依赖未安装完整、backend/.env 配置值非法、Python 版本过低（需 3.11+）"
    exit "$EXIT_PRECONDITION"
fi
write_ok "应用模块导入通过（Python ${PY_MAJOR}.${PY_MINOR}）"

# ---------------------------------------------------------------- 启动
mkdir -p "$LOG_DIR" "$RUN_DIR" 2>/dev/null || true

write_title "启动服务"
UVICORN_ARGS=(-m uvicorn app.main:app --host "$BIND_HOST" --port "$PORT" --log-level "$LOG_LEVEL")
write_info "命令：$PYTHON_BIN ${UVICORN_ARGS[*]}"

# setsid：脱离当前会话与进程组。这样发起启动的 shell（或管理后台的请求线程）
# 退出时不会连带收到 SIGHUP，服务能继续活着。
LAUNCH_METHOD="setsid"
if command -v setsid >/dev/null 2>&1; then
    ( cd "$BACKEND" && exec setsid env ACCESS_MODE="$ACCESS_MODE" PYTHONPATH="$BACKEND" \
        "$PYTHON_BIN" "${UVICORN_ARGS[@]}" ) >>"$OUT_LOG" 2>>"$ERR_LOG" </dev/null &
else
    LAUNCH_METHOD="nohup"
    ( cd "$BACKEND" && exec nohup env ACCESS_MODE="$ACCESS_MODE" PYTHONPATH="$BACKEND" \
        "$PYTHON_BIN" "${UVICORN_ARGS[@]}" ) >>"$OUT_LOG" 2>>"$ERR_LOG" </dev/null &
fi
disown 2>/dev/null || true

write_info "已拉起进程（方式 $LAUNCH_METHOD），等待健康检查（最长 ${WAIT_SECONDS} 秒）..."

if ! wait_healthy "$HEALTH_URL" "$WAIT_SECONDS"; then
    NEW_PID=$(printf '%s\n' $(listener_pids "$PORT") | head -n1)
    if [ -z "$NEW_PID" ]; then
        write_err "进程未能在端口 $PORT 上监听，已中止"
        show_log_tail "$ERR_LOG" 20
        show_log_tail "$OUT_LOG" 20
        remove_pid_file "$PID_FILE"
        exit "$EXIT_START_FAILED"
    fi
    write_err "${WAIT_SECONDS} 秒内未通过健康检查"
    show_log_tail "$ERR_LOG" 20
    write_warn "进程 PID $NEW_PID 仍在运行，可运行 ./stop.sh 结束它"
    write_pid_file "$PID_FILE" "$NEW_PID" "$BIND_HOST" "$PORT" "$PYTHON_BIN" "script"
    exit "$EXIT_START_FAILED"
fi

LISTENER_PID=$(printf '%s\n' $(listener_pids "$PORT") | head -n1)
write_ok "健康检查通过（PID ${LISTENER_PID:-?}）"
DETAIL=$(health_detail "$HEALTH_URL" 3)
[ -n "$DETAIL" ] && write_note "$DETAIL"

write_pid_file "$PID_FILE" "${LISTENER_PID:-0}" "$BIND_HOST" "$PORT" "$PYTHON_BIN" "script"

write_title "访问入口"
write_ok "工具页面 ：$BASE_URL"
write_info "接口文档 ：http://$PROBE_HOST:$PORT/docs"
write_info "实例 / 模式：$INSTANCE / $ACCESS_MODE"
write_info "运行日志 ：$OUT_LOG"
write_info "错误日志 ：$ERR_LOG"
write_info "PID 文件 ：$PID_FILE"
write_note "查看实时日志：tail -f $OUT_LOG"
write_note "停止服务请运行 ./stop.sh"

if [ "$OPEN_BROWSER" = "1" ]; then
    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$BASE_URL" >/dev/null 2>&1 & write_info "已尝试在默认浏览器打开"
    elif command -v open >/dev/null 2>&1; then
        open "$BASE_URL" >/dev/null 2>&1 & write_info "已尝试在默认浏览器打开"
    else
        write_warn "未找到 xdg-open / open，请手动访问上面的地址"
    fi
fi

printf '\n'
write_ok "启动完成（退出码 0）"
exit "$EXIT_OK"
