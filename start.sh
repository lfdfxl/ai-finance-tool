#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 一键启动（Linux / macOS）
#
#  与 Windows 的 start.bat 对应，默认同时拉起两个实例：
#    public  8848  普通用户只读页
#    admin   8849  管理后台（管理员登录 / 配置 / 备份恢复）
#
#  用法：
#    ./start.sh                    启动两个实例
#    ./start.sh --instance public  只启动普通用户实例
#    ./start.sh --instance admin   只启动管理实例
#    ./start.sh restart            先停再启（等价 ./restart.sh）
#    ./start.sh status             只检测，不做改动（等价 ./status.sh）
#    ./start.sh --no-install       找不到可用 Python 环境时只报错，不自动建 venv
#    ./start.sh --browser          启动成功后尝试打开浏览器（服务器环境通常不需要）
#    ./start.sh --wait 90          健康检查最长等待秒数
#
#  退出码沿用 start-service.sh：0 成功 / 1 前置条件 / 2 端口冲突 / 3 启动失败 / 4 未预期
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
RUNNER="$ROOT/scripts/start-service.sh"

if [ ! -x "$RUNNER" ]; then
    echo "[X] 缺少脚本或不可执行：$RUNNER" >&2
    echo "    请执行：chmod +x scripts/*.sh start.sh stop.sh restart.sh status.sh" >&2
    exit 1
fi

ACTION="start"
INSTANCE=""
PASSTHROUGH=()

while [ $# -gt 0 ]; do
    case "$1" in
        start|restart|status) ACTION="$1" ;;
        --instance|-i)        INSTANCE="${2:-public}"; shift ;;
        *)                    PASSTHROUGH+=("$1") ;;
    esac
    shift
done

# 单实例模式：参数原样转交
if [ -n "$INSTANCE" ]; then
    exec "$RUNNER" "$ACTION" --instance "$INSTANCE" ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
fi

# 只检测：两个实例都看一遍，任一异常则以非零退出
if [ "$ACTION" = "status" ]; then
    RC=0
    "$RUNNER" status --instance public ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"} || RC=$?
    PUBLIC_RC=$RC
    RC=0
    "$RUNNER" status --instance admin ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"} || RC=$?
    ADMIN_RC=$RC
    printf '\n  ------------------------------------------------------------\n'
    printf '  汇总：public 退出码 %s · admin 退出码 %s\n' "$PUBLIC_RC" "$ADMIN_RC"
    [ "$PUBLIC_RC" = "0" ] && [ "$ADMIN_RC" = "0" ] && exit 0
    exit 2
fi

# 双实例模式：public 成功后再起 admin（与 start.bat 顺序一致）
"$RUNNER" "$ACTION" --instance public ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
PUBLIC_RC=$?
if [ "$PUBLIC_RC" != "0" ]; then
    printf '\n'
    echo "  [X] public 实例未就绪（退出码 $PUBLIC_RC），跳过 admin 实例" >&2
    exit "$PUBLIC_RC"
fi

"$RUNNER" "$ACTION" --instance admin ${PASSTHROUGH[@]+"${PASSTHROUGH[@]}"}
ADMIN_RC=$?

printf '\n'
if [ "$ADMIN_RC" = "0" ]; then
    echo "  [OK] 两个实例均已就绪：http://127.0.0.1:8848/  ·  http://127.0.0.1:8849/"
    exit 0
fi
echo "  [X] admin 实例未就绪（退出码 $ADMIN_RC）" >&2
exit "$ADMIN_RC"
