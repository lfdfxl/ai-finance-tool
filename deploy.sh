#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 一键部署（Linux）
#
#  从仓库拉取源码，建虚拟环境、装依赖、生成 .env、装 systemd 并做健康检查。
#  目标目录已经是 git 仓库时**拒绝执行** —— 那种情况请用 ./update.sh。
#
#  用法：
#    sudo ./deploy.sh                       # 默认 /opt/ai-finance-tool，装服务，公网 0.0.0.0:8848
#    sudo ./deploy.sh --dir /srv/affin      # 换部署目录
#    sudo ./deploy.sh --port 9000 --bind 127.0.0.1
#    ./deploy.sh --no-systemd               # 不装服务，用仓库自带脚本后台启动（无需 root）
#    ./deploy.sh --local /opt/ai-finance-tool   # 原地部署已有源码目录，不 clone
#    ./deploy.sh -y                         # 免确认
#    ./deploy.sh --help
#
#  退出码：0 成功 / 1 前置条件不满足 / 3 目录已被占用 / 4 健康检查失败
#
#  作者: WorkBuddy    创建: 2026-11-29
# =============================================================================
set -euo pipefail

DEFAULT_REPO="https://github.com/lfdfxl/ai-finance-tool.git"
DEFAULT_DIR="/opt/ai-finance-tool"
DEFAULT_BRANCH="main"
DEFAULT_PORT="8848"

TARGET_DIR="$DEFAULT_DIR"
REPO_URL="$DEFAULT_REPO"
BRANCH="$DEFAULT_BRANCH"
PORT="$DEFAULT_PORT"
BIND="0.0.0.0"
PORT_SET=0
BIND_SET=0
USE_SYSTEMD=1
SKIP_DEPS=0
ASSUME_YES=0
LOCAL_SRC=""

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

usage() { sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

# ---------------------------------------------------------------- 参数
while [ $# -gt 0 ]; do
    case "$1" in
        --dir)        TARGET_DIR=${2:?--dir 需要路径}; shift 2 ;;
        --repo)       REPO_URL=${2:?--repo 需要 URL}; shift 2 ;;
        --branch)     BRANCH=${2:?--branch 需要分支名}; shift 2 ;;
        --port)       PORT=${2:?--port 需要端口}; PORT_SET=1; shift 2 ;;
        --bind)       BIND=${2:?--bind 需要地址}; BIND_SET=1; shift 2 ;;
        --local)      LOCAL_SRC=${2:?--local 需要路径}; shift 2 ;;
        --no-systemd) USE_SYSTEMD=0; shift ;;
        --skip-deps)  SKIP_DEPS=1; shift ;;
        -y|--yes)     ASSUME_YES=1; shift ;;
        -h|--help)    usage; exit 0 ;;
        *)            die "未知参数：$1（--help 查看用法）" ;;
    esac
done

# ---------------------------------------------------------------- 工具函数
require_cmd() { command -v "$1" >/dev/null 2>&1 || die "缺少命令：$1"; }

python_ok() {
    python3 - <<'PY' >/dev/null 2>&1
import sys
sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)
PY
}

port_busy() {
    local p=$1
    if command -v ss >/dev/null 2>&1; then
        # awk 读完全部输入再判，避免 `| grep -q` 提前退出触发 SIGPIPE
        ss -lnt 2>/dev/null | awk -v pat=":${p}\$" '$4 ~ pat {found=1} END {exit(found ? 0 : 1)}'
    elif command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1
    else
        return 1
    fi
}

#: 写 .env 键值：已有同名键则替换，没有则追加（.env.example 里大量键是注释掉的）
set_env() {
    local file=$1 key=$2 value=$3
    if grep -qE "^[[:space:]]*${key}=" "$file" 2>/dev/null; then
        sed -i -E "s|^[[:space:]]*${key}=.*|${key}=${value}|" "$file"
    else
        printf '\n%s=%s\n' "$key" "$value" >> "$file"
    fi
}

wait_healthy() {
    local url=$1 tries=${2:-30} i body
    for ((i = 1; i <= tries; i++)); do
        body=$(curl -fsS -m 2 "$url" 2>/dev/null || true)
        case "$body" in
            *'"status":"ok"'*|*'"status": "ok"'*) return 0 ;;
        esac
        sleep 2
    done
    return 1
}

confirm() {
    [ "$ASSUME_YES" = 1 ] && return 0
    local ans
    printf '  %s继续部署？[y/N] %s' "$C_BOLD" "$C_RESET"
    read -r ans || ans=""
    case "$ans" in y|Y|yes|YES) return 0 ;; *) die "已取消" 1 ;; esac
}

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

#: 复用已有 .env 时先查密钥：弱密钥下应用会拒绝启动，装完才发现太晚。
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
     换完需要在管理后台重新填写厂商密钥。" 3
            ;;
    esac
    if [ "${#key}" -lt 32 ]; then
        die "AUTH_SECRET_KEY 缺失或不足 32 位，服务无法启动。
     生成一个写进 $file：
       openssl rand -hex 32" 3
    fi
    if [ "$(env_get AUTO_CREATE_ADMIN "$file" || true)" = "true" ] \
        && [ "$(env_get ADMIN_INITIAL_PASSWORD "$file" || true)" = "Admin@123456" ]; then
        die "AUTO_CREATE_ADMIN=true 时不能沿用默认口令 Admin@123456（已随仓库公开）。
     在 $file 里设置 ADMIN_INITIAL_PASSWORD，或去掉 AUTO_CREATE_ADMIN 改走初始化引导。" 3
    fi
}

# ---------------------------------------------------------------- 计划
step "1/7" "部署计划"
info "目标目录  $TARGET_DIR"
if [ -n "$LOCAL_SRC" ]; then
    info "源码来源  本地目录 $LOCAL_SRC（不 clone）"
else
    info "源码来源  $REPO_URL（分支 $BRANCH）"
fi
info "监听地址  $BIND:$PORT"
info "服务方式  $([ "$USE_SYSTEMD" = 1 ] && echo 'systemd（开机自启）' || echo '仓库自带脚本，后台启动')"
confirm

# ---------------------------------------------------------------- 前置检查
step "2/7" "前置条件"
require_cmd git
ok "git $(git --version | awk '{print $3}')"

require_cmd python3
python_ok || die "需要 Python 3.11+，当前 $(python3 -V 2>&1)"
python3 -c 'import venv' >/dev/null 2>&1 || die "缺少 venv 模块（Debian/Ubuntu: apt install python3-venv）"
ok "$(python3 -V 2>&1)"

require_cmd curl
ok "curl"

if [ "$USE_SYSTEMD" = 1 ]; then
    [ "$(id -u)" -eq 0 ] || die "安装 systemd 系统服务需要 root：sudo ./deploy.sh，或加 --no-systemd"
    command -v systemctl >/dev/null 2>&1 || die "本机没有 systemd，请加 --no-systemd"
    ok "systemd"
fi

# ---------------------------------------------------------------- 目录
step "3/7" "准备源码"
if [ -n "$LOCAL_SRC" ]; then
    [ -d "$LOCAL_SRC" ] || die "本地目录不存在：$LOCAL_SRC"
    TARGET_DIR=$(cd "$LOCAL_SRC" && pwd)
    [ -f "$TARGET_DIR/backend/requirements.txt" ] || die "$TARGET_DIR 不像本项目根目录（缺 backend/requirements.txt）"
    ok "原地部署 $TARGET_DIR"
else
    if [ -d "$TARGET_DIR/.git" ]; then
        die "目标目录已是 git 仓库：$TARGET_DIR
     更新请用：$TARGET_DIR/update.sh（或 ./update.sh --dir $TARGET_DIR）" 3
    fi
    if [ -d "$TARGET_DIR" ] && [ -n "$(ls -A "$TARGET_DIR" 2>/dev/null || true)" ]; then
        die "目标目录非空且不是 git 仓库：$TARGET_DIR（换 --dir，或清理后再试）" 3
    fi
    mkdir -p "$(dirname "$TARGET_DIR")"
    info "clone $REPO_URL"
    CLONED=0
    for attempt in 1 2 3; do
        if git clone --quiet --branch "$BRANCH" "$REPO_URL" "$TARGET_DIR" 2>/dev/null; then
            CLONED=1
            break
        fi
        warn "第 $attempt 次 clone 失败（国内直连 GitHub 常超时）"
        [ -d "$TARGET_DIR" ] && rm -rf "$TARGET_DIR"
        [ "$attempt" -lt 3 ] && sleep 5
    done
    [ "$CLONED" = 1 ] || die "clone 失败，三种办法任选：
      --repo https://gitee.com/<你的镜像>/ai-finance-tool.git   换镜像
      --local /path/to/source                                   先上传源码再原地部署
      手动 git clone 到目标目录后，改用 ./deploy.sh --local <目录>" 1
    ok "已拉取 $(git -C "$TARGET_DIR" log --oneline -1)"
fi

BACKEND="$TARGET_DIR/backend"
VENV="$BACKEND/.venv"
ENV_FILE="$BACKEND/.env"

# 端口冲突早发现，别等装完 systemd 才失败
if port_busy "$PORT"; then
    die "端口 $PORT 已被占用，换 --port 或先停掉占用进程" 3
fi
ADMIN_PORT=$((PORT + 1))
[ "$PORT" = "$DEFAULT_PORT" ] && ADMIN_PORT=8849
if port_busy "$ADMIN_PORT"; then
    die "管理端口 $ADMIN_PORT 已被占用（通常意味着本机已有一套在跑），换 --port 或先停旧实例" 3
fi
ok "端口 $PORT / $ADMIN_PORT 空闲"

# ---------------------------------------------------------------- 依赖
step "4/7" "Python 虚拟环境"
if [ -x "$VENV/bin/python" ]; then
    info "复用已有 venv"
else
    python3 -m venv "$VENV" || die "创建 venv 失败"
fi
ok "$("$VENV/bin/python" -V 2>&1)"

if [ "$SKIP_DEPS" = 1 ]; then
    warn "按 --skip-deps 跳过依赖安装"
else
    info "安装依赖（首次约 1-2 分钟）"
    "$VENV/bin/pip" install -q --upgrade pip
    "$VENV/bin/pip" install -q -r "$BACKEND/requirements.txt" || die "依赖安装失败"
    ok "依赖就绪"
fi

# ---------------------------------------------------------------- 配置
step "5/7" "生成配置"
if [ -f "$ENV_FILE" ]; then
    info ".env 已存在，保留原有配置"
    check_secret_strength "$ENV_FILE"
    # 命令行显式给了监听参数就覆盖，否则静默忽略会让 --port 形同虚设
    if [ "$PORT_SET" = 1 ] || [ "$BIND_SET" = 1 ]; then
        warn "命令行指定了监听参数，覆盖 .env 里的 HOST/PORT"
        set_env "$ENV_FILE" HOST "$BIND"
        set_env "$ENV_FILE" PORT "$PORT"
        if [ "$PORT" != "$DEFAULT_PORT" ]; then
            set_env "$ENV_FILE" ADMIN_PORT "$((PORT + 1))"
        fi
        ok "已写入 HOST=$BIND PORT=$PORT"
    fi
else
    cp "$BACKEND/.env.example" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    set_env "$ENV_FILE" HOST "$BIND"
    set_env "$ENV_FILE" PORT "$PORT"
    # 改了公网端口就把管理端口顺延一格，避免两个实例抢默认的 8848/8849
    if [ "$PORT" != "$DEFAULT_PORT" ]; then
        set_env "$ENV_FILE" ADMIN_PORT "$((PORT + 1))"
    fi
    SECRET=$("$VENV/bin/python" -c 'import secrets; print(secrets.token_hex(32))')
    set_env "$ENV_FILE" AUTH_SECRET_KEY "$SECRET"
    ok "已从 .env.example 生成 .env，并写入随机 AUTH_SECRET_KEY"
    note "管理员账号不预置：首次访问 8849 走初始化引导自行设置"
fi

# ---------------------------------------------------------------- 启动
step "6/7" "启动服务"
HEALTH_URL="http://127.0.0.1:$PORT/api/v1/health"

if [ "$USE_SYSTEMD" = 1 ]; then
    info "安装 systemd 单元（affin-public / affin-admin）"
    # 单元名是固定的，一台机器只能有一套：目标目录不一致时直接拒绝，避免覆盖在跑的那套
    if systemctl cat affin-public.service >/dev/null 2>&1; then
        EXISTING_DIR=$(systemctl show affin-public -p WorkingDirectory --value 2>/dev/null || true)
        if [ "$EXISTING_DIR" != "$TARGET_DIR/backend" ]; then
            die "本机已安装 affin-public.service，工作目录是 $EXISTING_DIR
     与本次目标 $TARGET_DIR 不一致。同一台机器只能有一套服务；
     换目录请先：systemctl disable --now affin-public affin-admin
     再删除 /etc/systemd/system/affin-*.service" 3
        fi
    fi
    ( cd "$TARGET_DIR" && ./scripts/install-systemd.sh --no-start ) || die "systemd 单元安装失败"

    # 绑定地址写进 drop-in：模板默认只绑回环，公网访问必须单独放行 public
    if [ "$BIND" != "127.0.0.1" ]; then
        DROPIN_DIR="/etc/systemd/system/affin-public.service.d"
        mkdir -p "$DROPIN_DIR"
        printf '[Service]\nEnvironment=AFFIN_HOST=%s\nEnvironment=AFFIN_PORT=%s\n' \
            "$BIND" "$PORT" > "$DROPIN_DIR/bind.conf"
        ok "public 绑定 $BIND:$PORT（drop-in）"
    fi

    systemctl daemon-reload
    systemctl restart affin-public affin-admin
    ok "systemctl restart affin-public affin-admin"
else
    info "用仓库自带脚本后台启动"
    ( cd "$TARGET_DIR" && ./start.sh ) || die "启动失败，看 logs/ 下的错误日志"
    ok "start.sh 完成"
fi

# ---------------------------------------------------------------- 验证
step "7/7" "健康检查"
if wait_healthy "$HEALTH_URL" 30; then
    ok "$HEALTH_URL 返回 status=ok"
else
    warn "健康检查未通过，最近日志："
    tail -n 20 "$TARGET_DIR/logs/backend.err.log" 2>/dev/null || tail -n 20 "$TARGET_DIR/logs/public.err.log" 2>/dev/null || true
    die "服务未就绪，请按上面日志排查" 4
fi

printf '\n%s部署完成%s\n' "$C_GREEN$C_BOLD" "$C_RESET"
printf '  用户页      http://%s:%s/\n' "$BIND" "$PORT"
printf '  健康检查    %s\n' "$HEALTH_URL"
printf '  管理后台    仅绑回环，用 SSH 隧道打开：\n'
printf '              ssh -p <SSH端口> -L 8849:127.0.0.1:8849 <用户>@<服务器IP>\n'
printf '              然后浏览器访问 http://127.0.0.1:8849/ 完成管理员初始化\n'
printf '  日常更新    %s/update.sh\n' "$TARGET_DIR"
printf '  云服务器    安全组只放行 %s（管理端口不要对外）\n\n' "$PORT"
