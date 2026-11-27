#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 一键重启（Linux / macOS）
#
#  与 Windows 的 restart.bat 对应：先停两个实例，再按 public -> admin 顺序启动。
#
#  说明：本脚本在前台运行，会等待健康检查结果后返回。
#  管理后台的「服务启停」按钮调用它时，是用 setsid 脱离会话启动的，
#  因此 admin 自己被停掉也不会把重启流程带走（见 app/controller/service_control.py）。
#
#  用法：
#    ./restart.sh                    重启两个实例
#    ./restart.sh --instance admin   只重启管理实例
#
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

INSTANCE=""
PASSTHROUGH=()
while [ $# -gt 0 ]; do
    case "$1" in
        --instance|-i) INSTANCE="${2:-}"; shift ;;
        *)             PASSTHROUGH+=("$1") ;;
    esac
    shift
done

if [ -n "$INSTANCE" ]; then
    "$ROOT/stop.sh" --instance "$INSTANCE" ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
    STOP_RC=$?
    # 2 = 端口被无关进程占用，说明本服务已停，继续启动流程让它报冲突即可
    if [ "$STOP_RC" != "0" ] && [ "$STOP_RC" != "2" ]; then
        echo "  [X] 停止阶段失败（退出码 $STOP_RC），已中止重启" >&2
        exit "$STOP_RC"
    fi
    exec "$ROOT/start.sh" --instance "$INSTANCE" ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
fi

"$ROOT/stop.sh" ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
STOP_RC=$?
if [ "$STOP_RC" != "0" ] && [ "$STOP_RC" != "2" ]; then
    echo "  [X] 停止阶段失败（退出码 $STOP_RC），已中止重启" >&2
    exit "$STOP_RC"
fi

exec "$ROOT/start.sh" ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
