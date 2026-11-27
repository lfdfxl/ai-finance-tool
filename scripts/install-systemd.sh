#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 安装 systemd 服务（Linux）
#
#  把 deploy/systemd/*.service 模板里的路径占位符替换成本机实际路径，
#  安装为系统服务（或用户级服务），并设置开机自启。
#
#  用法：
#    sudo ./scripts/install-systemd.sh                 # 系统级，开机自启，立即运行
#    sudo ./scripts/install-systemd.sh --no-start      # 只安装不启动
#    ./scripts/install-systemd.sh --user               # 用户级（无需 root）
#    ./scripts/install-systemd.sh --instance public    # 只装一个实例
#    ./scripts/install-systemd.sh --dry-run            # 只打印将生成的单元，不落盘
#
#  注意：
#    - 装成系统服务后，启停请用 systemctl，不要再用 ./stop.sh ——
#      手动停止会被 Restart=always 立刻拉回来，两边会打架。
#    - 用户级服务默认只在登录会话中运行；要开机即启动需执行
#      sudo loginctl enable-linger <用户名>（脚本会提示）。
#
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=scripts/service-common.sh
. "$SCRIPT_DIR/service-common.sh"

resolve_paths

SCOPE="system"
INSTANCES="public admin"
DO_START=1
DRY_RUN=0

while [ $# -gt 0 ]; do
    case "$1" in
        --user)       SCOPE="user" ;;
        --no-start)   DO_START=0 ;;
        --dry-run)    DRY_RUN=1 ;;
        --instance|-i)
            case "${2:-}" in
                public|admin) INSTANCES="${2}" ;;
                both)         INSTANCES="public admin" ;;
                *) echo "[X] --instance 只接受 public / admin / both" >&2; exit 1 ;;
            esac
            shift ;;
        -h|--help)    sed -n '2,24p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)            echo "[X] 未知参数：$1" >&2; exit 1 ;;
    esac
    shift
done

if ! command -v systemctl >/dev/null 2>&1; then
    write_err "本机没有 systemctl，无法安装 systemd 服务"
    write_note "可改用 scripts/daemon.sh（无 systemd 的看护脚本）"
    exit "$EXIT_PRECONDITION"
fi

if [ "$SCOPE" = "system" ]; then
    if [ "${EUID:-$(id -u)}" -ne 0 ]; then
        write_err "安装系统级服务需要 root：请用 sudo 运行，或改用 --user"
        exit "$EXIT_PRECONDITION"
    fi
    UNIT_DIR="/etc/systemd/system"
    SYSTEMCTL=(systemctl)
else
    UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    SYSTEMCTL=(systemctl --user)
fi

RUN_USER=${SUDO_USER:-$(id -un)}
RUN_GROUP=$(id -gn "$RUN_USER" 2>/dev/null || id -gn)

# systemd 会把 % 当 specifier，路径里的 % 必须写成 %%
APP_ROOT="${ROOT//%/%%}"

write_title "安装信息"
write_info "项目根目录 ：$ROOT"
write_info "安装范围   ：$SCOPE"
write_info "单元目录   ：$UNIT_DIR"
write_info "运行账号   ：$RUN_USER:$RUN_GROUP"
write_info "实例       ：$INSTANCES"

if printf '%s' "$ROOT" | grep -q '[[:space:]]'; then
    write_warn "路径含空格：systemd 对这种路径支持有限，建议把项目移到无空格目录"
fi
if printf '%s' "$ROOT" | grep -q '%'; then
    write_warn "路径含 %：已按 systemd 规则转义为 %%"
fi

if [ ! -x "$SCRIPT_DIR/serve.sh" ]; then
    write_err "serve.sh 不可执行，请先运行：chmod +x scripts/*.sh *.sh"
    exit "$EXIT_PRECONDITION"
fi
if [ ! -x "$BACKEND/.venv/bin/python" ]; then
    write_warn "未检测到 backend/.venv —— 服务启动时会尝试使用系统 Python"
    write_note "建议先运行一次 ./start.sh，让它把依赖装齐"
fi

mkdir -p "$LOG_DIR" 2>/dev/null || true

render_unit() {
    local name=$1 dest=$2 content
    content=$(cat "$SCRIPT_DIR/../deploy/systemd/affin-$name.service") || return 1
    content=${content//@APP_ROOT@/$APP_ROOT}
    content=${content//@RUN_USER@/$RUN_USER}
    content=${content//@RUN_GROUP@/$RUN_GROUP}
    if [ "$SCOPE" = "user" ]; then
        # 用户级服务不允许指定 User=/Group=
        content=$(printf '%s\n' "$content" | grep -v -E '^(User|Group)=')
    fi
    if [ "$DRY_RUN" = "1" ]; then
        printf '\n----- %s -----\n%s\n' "$dest" "$content"
        return 0
    fi
    printf '%s\n' "$content" > "$dest"
}

INSTALLED=""
for name in $INSTANCES; do
    dest="$UNIT_DIR/affin-$name.service"
    if [ "$DRY_RUN" != "1" ]; then
        if ! mkdir -p "$UNIT_DIR" 2>/dev/null; then
            write_err "无法创建目录：$UNIT_DIR"
            exit "$EXIT_PRECONDITION"
        fi
    fi
    if ! render_unit "$name" "$dest"; then
        write_err "模板缺失：deploy/systemd/affin-$name.service"
        exit "$EXIT_PRECONDITION"
    fi
    [ "$DRY_RUN" = "1" ] || write_ok "已写入 $dest"
    INSTALLED="$INSTALLED affin-$name.service"
done

if [ "$DRY_RUN" = "1" ]; then
    printf '\n'
    write_info "dry-run：未做任何改动"
    exit "$EXIT_OK"
fi

write_title "启用服务"
"${SYSTEMCTL[@]}" daemon-reload || { write_err "systemctl daemon-reload 失败"; exit "$EXIT_UNEXPECTED"; }

for unit in $INSTALLED; do
    if [ "$DO_START" = "1" ]; then
        "${SYSTEMCTL[@]}" enable --now "$unit" || {
            write_err "启用失败：$unit"
            "${SYSTEMCTL[@]}" status "$unit" --no-pager -l | tail -n 20
            exit "$EXIT_UNEXPECTED"
        }
        write_ok "已启用并启动：$unit"
    else
        "${SYSTEMCTL[@]}" enable "$unit" || { write_err "设置自启失败：$unit"; exit "$EXIT_UNEXPECTED"; }
        write_ok "已设置开机自启（未启动）：$unit"
    fi
done

write_title "状态"
for unit in $INSTALLED; do
    printf '\n'
    "${SYSTEMCTL[@]}" status "$unit" --no-pager -l | head -n 12
done

printf '\n'
write_ok "安装完成"
write_note "查看日志：journalctl -u affin-public -f"
write_note "启停服务：sudo systemctl restart affin-public affin-admin"
write_note "提示：已装成服务后不要再用 ./stop.sh，两边会打架"
if [ "$SCOPE" = "user" ]; then
    write_note "用户级服务要开机自启，需执行：sudo loginctl enable-linger $RUN_USER"
fi
exit "$EXIT_OK"
