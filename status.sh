#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 运行状态（Linux / macOS）
#
#  与 `start.bat status` 等价，只检测、不改动任何进程。
#  依次报告 public(8848) 与 admin(8849) 的：端口监听者、进程身份、
#  健康检查结果、PID 文件内容。
#
#  用法：
#    ./status.sh                 两个实例都看
#    ./status.sh --instance admin
#
#  退出码：0 两个实例都健康 / 2 至少一个未就绪或端口被无关进程占用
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

INSTANCE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --instance|-i) INSTANCE="${2:-}"; shift ;;
        -h|--help)     sed -n '2,16p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    esac
    shift
done

if [ -n "$INSTANCE" ]; then
    exec "$RUNNER" status --instance "$INSTANCE"
fi

RC_PUBLIC=0
RC_ADMIN=0
"$RUNNER" status --instance public || RC_PUBLIC=$?
"$RUNNER" status --instance admin || RC_ADMIN=$?

printf '\n  ------------------------------------------------------------\n'
printf '  汇总：public=%s · admin=%s（0=健康或未运行且端口空闲，2=端口被无关进程占用）\n' \
    "$RC_PUBLIC" "$RC_ADMIN"
[ "$RC_PUBLIC" = "0" ] && [ "$RC_ADMIN" = "0" ] && exit 0
exit 2
