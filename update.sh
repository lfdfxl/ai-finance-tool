#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 一键更新（Linux）
#
#  拉取远端最新提交 -> 备份数据库与配置 -> 硬同步源码 -> 依赖有变化才重装
#  -> 重启服务 -> 健康检查。健康检查不过会自动回滚到更新前的提交。
#
#  用法：
#    sudo ./update.sh                 # 更新到 origin/main 并重启 systemd 服务
#    sudo ./update.sh --check         # 只看有没有新版本，什么都不改
#    sudo ./update.sh --branch dev    # 换分支
#    sudo ./update.sh --no-restart    # 只同步源码，自己择时重启
#    sudo ./update.sh --no-backup     # 跳过备份（不建议）
#    ./update.sh --dir /srv/affin     # 目标目录不是脚本所在目录时
#    ./update.sh --force              # 丢弃本地已跟踪文件的改动（默认会 stash）
#
#  退出码：0 成功或无更新 / 1 前置条件不满足 / 2 本地改动阻止更新
#         4 健康检查失败（已尝试回滚）/ 5 备份失败
#
#  作者: WorkBuddy    创建: 2026-11-29
# =============================================================================
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
APP="$SCRIPT_DIR"
BRANCH=""
DO_BACKUP=1
DO_RESTART=1
CHECK_ONLY=0
FORCE=0
ASSUME_YES=0
KEEP_BACKUPS=5

# ---------------------------------------------------------------- 输出
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_RESET=$'\033[0m'; C_CYAN=$'\033[36m'; C_GRAY=$'\033[90m'
    C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'; C_BOLD=$'\033[1m'
else
    C_RESET=''; C_CYAN=''; C_GRAY=''; C_GREEN=''; C_YELLOW=''; C_RED=''; C_BOLD=''
fi

step() { printf '\n%s[%s]%s %s\n' "$C_CYAN" "$1" "$C_RESET" "$2"; }
ok()   { printf '  %s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$1"; }
info() { printf '  [-] %s\n' "$1"; }
warn() { printf '  %s[!]%s %s\n' "$C_YELLOW" "$C_RESET" "$1"; }
note() { printf '      %s%s%s\n' "$C_GRAY" "$1" "$C_RESET"; }
die()  { printf '  %s[X]%s %s\n' "$C_RED" "$C_RESET" "$1" >&2; exit "${2:-1}"; }

usage() { sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

# ---------------------------------------------------------------- 参数
while [ $# -gt 0 ]; do
    case "$1" in
        --dir)         APP=${2:?--dir 需要路径}; shift 2 ;;
        --branch)      BRANCH=${2:?--branch 需要分支名}; shift 2 ;;
        --no-backup)   DO_BACKUP=0; shift ;;
        --no-restart)  DO_RESTART=0; shift ;;
        --check)       CHECK_ONLY=1; shift ;;
        --force)       FORCE=1; shift ;;
        -y|--yes)      ASSUME_YES=1; shift ;;
        -h|--help)     usage; exit 0 ;;
        *)             die "未知参数：$1（--help 查看用法）" ;;
    esac
done

APP=$(cd "$APP" && pwd)
BACKEND="$APP/backend"
VENV="$BACKEND/.venv"
ENV_FILE="$BACKEND/.env"
DB_FILE="$BACKEND/data/affin.db"
BACKUP_DIR="$(dirname "$APP")/backup"
STAMP=$(date +%Y%m%d-%H%M%S)

# ---------------------------------------------------------------- 工具函数
env_get() {
    local key=$1 file=$2 line val
    [ -f "$file" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        line=${line%$'\r'}
        case "$line" in ''|\#*) continue ;; esac
        case "$line" in
            "$key="*)
                val=${line#"$key="}
                case "$val" in
                    \"*\") val=${val#\"}; val=${val%\"} ;;
                    \'*\') val=${val#\'}; val=${val%\'} ;;
                esac
                printf '%s' "$val"
                return 0
                ;;
        esac
    done < "$file"
    return 1
}

wait_healthy() {
    local url=$1 tries=${2:-30} i body
    for ((i = 1; i <= tries; i++)); do
        body=$(curl -fsS -m 2 "$url" 2>/dev/null || true)
        # 不用 `curl | grep -q`：grep 命中即退出会让 curl 收到 SIGPIPE，
        # 在 pipefail 下整条管道返回非 0，健康实例被误判成失败
        case "$body" in
            *'"status":"ok"'*|*'"status": "ok"'*) return 0 ;;
        esac
        sleep 2
    done
    return 1
}

#: 启动守卫会在弱密钥下拒绝启动。这里提前检查，避免更新后启动失败再回滚。
#: 不自动轮换：换密钥会让已签发的令牌与库里加密的厂商密钥全部失效。
check_secret_strength() {
    local file=$1 key
    key=$(env_get AUTH_SECRET_KEY "$file" || true)
    case "$key" in
        dev-only-change-me|change-me|changeme|secret)
            die "AUTH_SECRET_KEY 仍是公开仓库里的弱值，服务无法启动。
     生成一个新的写进 $file：
       openssl rand -hex 32
     注意：换密钥会让已签发的登录令牌与「模型配置」里加密的厂商密钥失效，
     换完需要在管理后台重新填写厂商密钥。" 1
            ;;
    esac
    if [ "${#key}" -lt 32 ]; then
        die "AUTH_SECRET_KEY 缺失或不足 32 位，服务无法启动。
     生成一个写进 $file：
       openssl rand -hex 32" 1
    fi
    if [ "$(env_get AUTO_CREATE_ADMIN "$file" || true)" = "true" ] \
        && [ "$(env_get ADMIN_INITIAL_PASSWORD "$file" || true)" = "Admin@123456" ]; then
        die "AUTO_CREATE_ADMIN=true 时不能沿用默认口令 Admin@123456（已随仓库公开）。
     在 $file 里设置 ADMIN_INITIAL_PASSWORD，或去掉 AUTO_CREATE_ADMIN 改走初始化引导。" 1
    fi
}

#: 用 sqlite3 的在线备份 API 拍一致性快照，不必停服务
backup_db() {
    local dst=$1
    "$VENV/bin/python" - "$DB_FILE" "$dst" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
dst = sqlite3.connect(dst_path)
with dst:
    src.backup(dst)
dst.close()
src.close()
PY
}

restart_services() {
    # 用 systemctl cat 判存在，不要用 `list-unit-files | grep -q`：
    # grep 提前退出会让 systemctl 收到 SIGPIPE，pipefail 下判定为「没有 systemd」，
    # 于是错误地改走 restart.sh —— 那会绕过 systemd 的绑定配置（public 退回只绑回环），
    # 还会和 Restart=always 抢端口。
    if command -v systemctl >/dev/null 2>&1 \
        && systemctl cat affin-public.service >/dev/null 2>&1; then
        systemctl restart affin-public affin-admin
        ok "systemctl restart affin-public affin-admin"
    else
        ( cd "$APP" && ./restart.sh ) || return 1
        ok "restart.sh 完成"
    fi
}

# ---------------------------------------------------------------- 1 前置检查
step "1/6" "前置条件"
[ -d "$APP/.git" ] || die "$APP 不是 git 仓库（首次部署请用 ./deploy.sh）"
[ -x "$VENV/bin/python" ] || die "缺少 venv：$VENV（首次部署请用 ./deploy.sh）"
command -v curl >/dev/null 2>&1 || die "缺少命令：curl"
# 先查密钥：弱密钥下新版本会拒绝启动，等到重启失败再回滚太晚
check_secret_strength "$ENV_FILE"

OLD_COMMIT=$(git -C "$APP" rev-parse HEAD)
[ -n "$BRANCH" ] || BRANCH=$(git -C "$APP" rev-parse --abbrev-ref HEAD)
[ "$BRANCH" = "HEAD" ] && BRANCH="main"

PORT=$(env_get PORT "$ENV_FILE" || true)
PORT=${PORT:-8848}
HEALTH_URL="http://127.0.0.1:$PORT/api/v1/health"

ok "目录 $APP"
ok "分支 $BRANCH @ $(git -C "$APP" log --oneline -1 | cut -c1-8)"

# ---------------------------------------------------------------- 2 取远端
step "2/6" "检查远端"
git -C "$APP" fetch --quiet --prune origin "$BRANCH" || die "fetch 失败（检查网络或远端权限）"
NEW_COMMIT=$(git -C "$APP" rev-parse "origin/$BRANCH")

if [ "$OLD_COMMIT" = "$NEW_COMMIT" ]; then
    ok "已是最新：$(git -C "$APP" log --oneline -1)"
    exit 0
fi

COUNT=$(git -C "$APP" rev-list --count "$OLD_COMMIT..$NEW_COMMIT")
info "落后 $COUNT 个提交"
git -C "$APP" log --oneline "$OLD_COMMIT..$NEW_COMMIT" | sed 's/^/      /'

if [ "$CHECK_ONLY" = 1 ]; then
    note "--check 只检查，未做任何改动"
    exit 0
fi

if [ "$ASSUME_YES" != 1 ]; then
    printf '  %s开始更新？[y/N] %s' "$C_BOLD" "$C_RESET"
    read -r ans || ans=""
    case "$ans" in y|Y|yes|YES) ;; *) die "已取消" 1 ;; esac
fi

# ---------------------------------------------------------------- 3 本地改动
step "3/6" "本地改动"
DIRTY=$(git -C "$APP" status --porcelain --untracked-files=no)
if [ -n "$DIRTY" ]; then
    echo "$DIRTY" | sed 's/^/      /'
    if [ "$FORCE" = 1 ]; then
        warn "按 --force 丢弃上述改动"
        git -C "$APP" checkout -- .
    else
        STASH_MSG="pre-update-$STAMP"
        git -C "$APP" stash push -q -m "$STASH_MSG" -- . || die "stash 失败，加 --force 可强制覆盖" 2
        ok "已 stash 为 $STASH_MSG"
        note "恢复：git -C $APP stash pop"
    fi
else
    ok "工作区干净"
fi

# ---------------------------------------------------------------- 4 备份
step "4/6" "备份"
if [ "$DO_BACKUP" = 1 ]; then
    mkdir -p "$BACKUP_DIR" || die "无法创建备份目录 $BACKUP_DIR" 5

    if [ -f "$DB_FILE" ]; then
        backup_db "$BACKUP_DIR/affin-$STAMP.db" || die "数据库备份失败（未做任何改动）" 5
        ok "数据库 $(du -h "$BACKUP_DIR/affin-$STAMP.db" | cut -f1)  ->  $BACKUP_DIR/affin-$STAMP.db"
    else
        warn "没有数据库文件（$DB_FILE），跳过"
    fi

    if [ -f "$ENV_FILE" ]; then
        cp -a "$ENV_FILE" "$BACKUP_DIR/env-$STAMP.bak"
        ok "配置 -> $BACKUP_DIR/env-$STAMP.bak"
    fi

    printf '%s %s\n' "$OLD_COMMIT" "$STAMP" > "$BACKUP_DIR/commit-$STAMP.txt"
    git -C "$APP" log --oneline -1 >> "$BACKUP_DIR/commit-$STAMP.txt"

    # 只留最近 N 份，前缀匹配避免误删别的文件
    for prefix in affin env commit; do
        ls -1t "$BACKUP_DIR/$prefix"-* 2>/dev/null | tail -n "+$((KEEP_BACKUPS + 1))" | while read -r old; do
            rm -f "$old"
        done
    done
    note "保留最近 $KEEP_BACKUPS 份"
else
    warn "按 --no-backup 跳过备份"
fi

# ---------------------------------------------------------------- 5 同步
step "5/6" "同步源码"
REQ_BEFORE=$(git -C "$APP" rev-parse "$OLD_COMMIT:backend/requirements.txt" 2>/dev/null || echo "-")
git -C "$APP" reset --quiet --hard "$NEW_COMMIT" || die "同步失败（工作区可能被占用）"
ok "已切到 $(git -C "$APP" log --oneline -1)"

REQ_AFTER=$(git -C "$APP" rev-parse "HEAD:backend/requirements.txt" 2>/dev/null || echo "-")
if [ "$REQ_BEFORE" != "$REQ_AFTER" ]; then
    info "requirements.txt 有变化，重装依赖"
    if ! "$VENV/bin/pip" install -q -r "$BACKEND/requirements.txt"; then
        # 停在「新代码 + 旧依赖」是最危险的中间态：服务当前还是旧进程，
        # 但下次重启会因缺依赖起不来。这里直接把代码退回旧 commit。
        warn "依赖安装失败，回滚源码到 $(echo "$OLD_COMMIT" | cut -c1-8)"
        git -C "$APP" reset --quiet --hard "$OLD_COMMIT" || die "依赖安装失败且回滚失败，需人工介入" 4
        die "依赖安装失败（已回滚，服务未重启）" 4
    fi
    ok "依赖已更新"
else
    ok "依赖未变化，跳过 pip"
fi

# 新增迁移会在下次启动时自动应用
MIG_NEW=$(git -C "$APP" diff --name-only "$OLD_COMMIT" "$NEW_COMMIT" -- backend/migrations 2>/dev/null | wc -l)
[ "$MIG_NEW" -gt 0 ] && warn "本次含 $MIG_NEW 个迁移脚本，重启时自动应用（迁移只增不删，回滚代码不会回滚表结构）"

# ---------------------------------------------------------------- 6 重启与验证
step "6/6" "重启与验证"
if [ "$DO_RESTART" = 0 ]; then
    warn "按 --no-restart 未重启，源码已就绪，记得手动执行 restart"
    exit 0
fi

if ! restart_services; then
    warn "重启命令失败，日志尾部："
    tail -n 15 "$APP/logs/backend.err.log" 2>/dev/null || tail -n 15 "$APP/logs/public.err.log" 2>/dev/null || true
    die "重启失败，需人工介入" 4
fi

if wait_healthy "$HEALTH_URL" 30; then
    ok "$HEALTH_URL 返回 status=ok"
    printf '\n%s更新完成%s  %s -> %s\n' "$C_GREEN$C_BOLD" "$C_RESET" \
        "$(echo "$OLD_COMMIT" | cut -c1-8)" "$(echo "$NEW_COMMIT" | cut -c1-8)"
    [ "$DO_BACKUP" = 1 ] && printf '  回滚参考  git -C %s reset --hard %s\n\n' "$APP" "$OLD_COMMIT"
    exit 0
fi

# 健康检查失败 -> 回滚
warn "健康检查未通过，开始回滚"
tail -n 20 "$APP/logs/backend.err.log" 2>/dev/null || tail -n 20 "$APP/logs/public.err.log" 2>/dev/null || true
git -C "$APP" reset --quiet --hard "$OLD_COMMIT" || die "回滚失败，需人工介入" 4
ok "代码已回滚到 $(echo "$OLD_COMMIT" | cut -c1-8)"
restart_services || warn "回滚后重启仍失败"
if wait_healthy "$HEALTH_URL" 20; then
    ok "已恢复到更新前状态"
    note "新版本引入的问题请查 $BACKUP_DIR 与 logs/"
else
    warn "回滚后仍未通过健康检查，需人工介入"
fi
die "更新失败（已回滚）" 4
