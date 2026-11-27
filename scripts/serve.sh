#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 前台运行入口（供 systemd / 守护脚本调用）
#
#  与 start-service.sh 的区别：
#    start-service.sh  后台拉起 + 健康检查 + 写 PID 文件，给人手动用
#    serve.sh          前台 exec uvicorn，进程生命周期交给调用方（systemd / daemon.sh）
#
#  因为最后是 exec，systemd 的 SIGTERM 会直接落到 uvicorn 进程上，
#  停机能走正常的优雅关闭路径（不像 Windows 只能终止进程）。
#
#  用法：
#    ./scripts/serve.sh --instance public
#    ./scripts/serve.sh --instance admin
#
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=scripts/service-common.sh
. "$SCRIPT_DIR/service-common.sh"

INSTANCE_ARG="public"
while [ $# -gt 0 ]; do
    case "$1" in
        --instance|-i) INSTANCE_ARG="${2:-public}"; shift ;;
        -h|--help)     sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)             echo "[X] 未知参数：$1" >&2; exit 1 ;;
    esac
    shift
done

resolve_paths
apply_instance_paths "$INSTANCE_ARG"
load_base_config
apply_instance_config "$INSTANCE"

mkdir -p "$LOG_DIR" "$RUN_DIR" 2>/dev/null || true

write_info "项目根目录 ：$ROOT"
write_info "监听地址   ：$BIND_HOST:$PORT"
write_info "实例 / 模式：$INSTANCE / $ACCESS_MODE"

# 前台运行不允许自动装依赖：systemd 环境下装包失败只会变成无限重启，
# 不如在日志里明确报错，由人来处理。
if ! resolve_python 1; then
    write_err "无法启动：$PY_REASON"
    exit "$EXIT_PRECONDITION"
fi
write_ok "Python 解释器：$PYTHON_BIN"

write_info "启动：$PYTHON_BIN -m uvicorn app.main:app --host $BIND_HOST --port $PORT --log-level $LOG_LEVEL"

cd "$BACKEND" || { write_err "无法进入后端目录：$BACKEND"; exit "$EXIT_PRECONDITION"; }
export ACCESS_MODE
export PYTHONPATH="$BACKEND"
export PYTHONUNBUFFERED=1

# exec：替换当前 shell，信号与退出码直接反映 uvicorn 的真实状态
exec "$PYTHON_BIN" -m uvicorn app.main:app \
    --host "$BIND_HOST" --port "$PORT" --log-level "$LOG_LEVEL"
