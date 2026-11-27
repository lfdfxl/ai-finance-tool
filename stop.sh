#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 一键停止（Linux / macOS）
#
#  与 Windows 的 stop.bat 对应。停止顺序：先 admin（管理端），后 public（用户端），
#  避免管理端在停止过程中还触发重启逻辑。
#
#  用法：
#    ./stop.sh                    停止两个实例
#    ./stop.sh --instance public  只停止普通用户实例
#    ./stop.sh --instance admin   只停止管理实例
#    ./stop.sh status             只检测，不做改动
#    ./stop.sh --port-only        只处理配置端口，不动跑在其它端口的本服务进程
#
#  退出码：0 已停止或本就没运行 / 2 端口被无关进程占用 / 4 有进程未能结束
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
RUNNER="$ROOT/scripts/stop-service.sh"

if [ ! -x "$RUNNER" ]; then
    echo "[X] 缺少脚本或不可执行：$RUNNER" >&2
    echo "    请执行：chmod +x scripts/*.sh start.sh stop.sh restart.sh status.sh" >&2
    exit 1
fi

ACTION="stop"
INSTANCE=""
PASSTHROUGH=()

while [ $# -gt 0 ]; do
    case "$1" in
        stop|status)      ACTION="$1" ;;
        --instance|-i)    INSTANCE="${2:-public}"; shift ;;
        *)                PASSTHROUGH+=("$1") ;;
    esac
    shift
done

if [ -n "$INSTANCE" ]; then
    exec "$RUNNER" "$ACTION" --instance "$INSTANCE" ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
fi

RC_ADMIN=0
RC_PUBLIC=0

"$RUNNER" "$ACTION" --instance admin ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"} || RC_ADMIN=$?
"$RUNNER" "$ACTION" --instance public ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"} || RC_PUBLIC=$?

if [ "$ACTION" = "status" ]; then
    printf '\n  ------------------------------------------------------------\n'
    printf '  汇总：admin 退出码 %s · public 退出码 %s\n' "$RC_ADMIN" "$RC_PUBLIC"
    [ "$RC_ADMIN" = "0" ] && [ "$RC_PUBLIC" = "0" ] && exit 0
    exit 2
fi

printf '\n'
# 2 表示「端口被无关进程占用」——本服务确实已经停了，不应视为失败
if { [ "$RC_ADMIN" = "0" ] || [ "$RC_ADMIN" = "2" ]; } && \
   { [ "$RC_PUBLIC" = "0" ] || [ "$RC_PUBLIC" = "2" ]; }; then
    echo "  [OK] 停止完成：admin=$RC_ADMIN · public=$RC_PUBLIC"
    exit 0
fi
echo "  [X] 停止未完全成功：admin=$RC_ADMIN · public=$RC_PUBLIC" >&2
exit 4
