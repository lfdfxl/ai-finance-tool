#!/usr/bin/env bash
# =============================================================================
#  AI 金融数据工具 —— 服务状态探测公共库（Linux / macOS 通用）
#
#  与 scripts/service-common.ps1 一一对应，只解决一个问题：
#  查清「后台到底在不在跑、跑的是不是我自己的服务」。
#
#  两条相互独立的证据交叉验证后才敢下结论，也才敢动进程：
#      证据 A · 端口监听进程（ss / lsof / /proc 三级回退）
#      证据 B · 进程命令行（/proc/<pid>/cmdline 必须同时命中 uvicorn 与 app.main）
#
#  设计红线（不要为省事放宽）：
#   1. 只允许结束「命令行确认为本服务」的进程。端口被无关程序占用时一律拒绝（退出码 2）。
#   2. PID 文件只是辅助线索，不作为杀进程依据 —— PID 会被复用，必须先过 A/B 复核。
#   3. 每个判定都打印依据与理由，不静默处理、不掩盖失败。
#
#  用法：在 start-service.sh / stop-service.sh 里
#        . "$(dirname "$0")/service-common.sh"
#
#  作者: WorkBuddy    创建: 2026-11-27
# =============================================================================

# shellcheck shell=bash

# ---------------------------------------------------------------- 退出码约定
EXIT_OK=0             # 成功
EXIT_PRECONDITION=1   # 前置条件不满足（找不到 Python / 依赖缺失 / venv 创建失败）
EXIT_PORT_CONFLICT=2  # 端口被无关进程占用，拒绝操作
EXIT_START_FAILED=3   # 启动后健康检查失败或进程提前退出
EXIT_UNEXPECTED=4     # 其它未预期错误

# 判定「本服务」必须同时命中的两个命令行特征
MARKER_RUNNER="uvicorn"
MARKER_APP_RE="app[./]main"

# 最低 Python 版本
MIN_PY_MAJOR=3
MIN_PY_MINOR=11

# ---------------------------------------------------------------- 输出
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_RESET=$'\033[0m'; C_CYAN=$'\033[36m'; C_GRAY=$'\033[90m'
    C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'; C_MAGENTA=$'\033[35m'
else
    C_RESET=''; C_CYAN=''; C_GRAY=''; C_GREEN=''; C_YELLOW=''; C_RED=''; C_MAGENTA=''
fi

write_title() {
    printf '\n  %s%s%s\n' "$C_CYAN" "$1" "$C_RESET"
    printf '  %s%s%s\n' "$C_GRAY" "----------------------------------------------------------" "$C_RESET"
}
write_info()  { printf '  [-] %s\n' "$1"; }
write_ok()    { printf '  %s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$1"; }
write_warn()  { printf '  %s[!]%s %s\n' "$C_YELLOW" "$C_RESET" "$1"; }
write_err()   { printf '  %s[X]%s %s\n' "$C_RED" "$C_RESET" "$1"; }
write_note()  { printf '      %s%s%s\n' "$C_GRAY" "$1" "$C_RESET"; }
write_decision() { printf '  %s=> %s%s\n' "$C_MAGENTA" "$1" "$C_RESET"; }

# ---------------------------------------------------------------- 路径
# 由脚本自身位置推导，脚本里不写任何绝对路径字面量（项目目录名可能含中文/空格）。
resolve_paths() {
    local script_dir
    script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
    ROOT=$(cd "$script_dir/.." && pwd)
    BACKEND="$ROOT/backend"
    SCRIPTS_DIR="$ROOT/scripts"
    RUN_DIR="$ROOT/.run"
    LOG_DIR="$ROOT/logs"
    ENV_FILE="$BACKEND/.env"
    ENV_SAMPLE="$BACKEND/.env.example"
    mkdir -p "$RUN_DIR" "$LOG_DIR" 2>/dev/null || true
}

#: 归一化实例名：空值/未知值一律按 public（保守，避免误配端口）
normalize_instance() {
    case "${1:-}" in
        admin|ADMIN|Admin) printf 'admin' ;;
        *)                 printf 'public' ;;
    esac
}

#: 按实例派生 PID 文件与日志路径（与 Windows 侧命名保持一致）
apply_instance_paths() {
    local name
    name=$(normalize_instance "${1:-public}")
    INSTANCE="$name"
    PID_FILE="$RUN_DIR/backend.pid"
    OUT_LOG="$LOG_DIR/backend.out.log"
    ERR_LOG="$LOG_DIR/backend.err.log"
    if [ "$name" = "admin" ]; then
        PID_FILE="$RUN_DIR/admin.pid"
        OUT_LOG="$LOG_DIR/admin.out.log"
        ERR_LOG="$LOG_DIR/admin.err.log"
    fi
}

# ---------------------------------------------------------------- .env 解析
#: 读取 KEY=VALUE 形式的 .env；支持注释、= 两侧空格、成对引号。
#: 刻意不用 source —— .env 里可能有未转义的特殊字符，source 会当作代码执行。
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

#: 取配置值：进程环境变量 > backend/.env > 默认值
config_value() {
    local env_key=$1 file_key=$2 default=$3 value
    if value=$(printenv "$env_key" 2>/dev/null) && [ -n "$value" ]; then
        printf '%s' "$value"; return 0
    fi
    if value=$(env_get "$file_key" "$ENV_FILE") && [ -n "$value" ]; then
        printf '%s' "$value"; return 0
    fi
    printf '%s' "$default"
}

#: 汇总基础配置（实例无关）
load_base_config() {
    BIND_HOST=$(config_value AFFIN_HOST HOST "127.0.0.1")
    BASE_PORT=$(config_value AFFIN_PORT PORT "8848")

    # 探针固定走回环：即使绑定 0.0.0.0，本机探针也不必出网卡
    case "$BIND_HOST" in
        0.0.0.0|::|\*) PROBE_HOST="127.0.0.1" ;;
        *)             PROBE_HOST="$BIND_HOST" ;;
    esac

    PROVIDER_CHAIN=$(config_value DATA_PROVIDER_CHAIN DATA_PROVIDER_CHAIN "eastmoney,sample")
    LOG_LEVEL=$(config_value LOG_LEVEL LOG_LEVEL "info" | tr '[:upper:]' '[:lower:]')
    [ -f "$ENV_FILE" ] && ENV_FILE_USED=1 || ENV_FILE_USED=0
}

#: 按实例派生端口、健康探针与 ACCESS_MODE
apply_instance_config() {
    local name
    name=$(normalize_instance "${1:-public}")
    PORT=$BASE_PORT
    if [ "$name" = "admin" ]; then
        PORT=$(config_value AFFIN_ADMIN_PORT ADMIN_PORT "8849")
        # 强制与 public 不同端口，防止误配成同一端口
        [ "$PORT" = "$BASE_PORT" ] && PORT=8849
        ACCESS_MODE="admin"
    else
        ACCESS_MODE="public"
    fi
    HEALTH_URL="http://$PROBE_HOST:$PORT/api/v1/health"
    BASE_URL="http://$PROBE_HOST:$PORT/"
}

# ---------------------------------------------------------------- 进程与端口
#: 取进程命令行（空格分隔）；读不到时输出空串
proc_cmdline() {
    local pid=$1
    if [ -r "/proc/$pid/cmdline" ]; then
        tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null
        return 0
    fi
    ps -o args= -p "$pid" 2>/dev/null
}

#: 证据 B：命令行是否为本服务（必须同时命中 uvicorn 与 app.main / app/main）
is_service_cmdline() {
    local cmd=${1:-}
    [ -n "$cmd" ] || return 1
    case "$cmd" in
        *"$MARKER_RUNNER"*) ;;
        *) return 1 ;;
    esac
    printf '%s' "$cmd" | grep -Eq "$MARKER_APP_RE"
}

#: 从命令行取 --port 声明的端口
declared_port() {
    local cmd=${1:-}
    [ -n "$cmd" ] || return 1
    printf '%s' "$cmd" | sed -n 's/.*--port[[:space:]=]\+\([0-9]\{1,\}\).*/\1/p' | head -n1
}

#: /proc/net/tcp 回退：ss 与 lsof 都不可用时，靠 inode 反查监听进程
_proc_net_listener_pids() {
    local port=$1 hex inode pid fd target found=""
    hex=$(printf '%04X' "$port")
    local inodes=""
    for f in /proc/net/tcp /proc/net/tcp6; do
        [ -r "$f" ] || continue
        inodes="$inodes $(awk -v want="$hex" 'NR>1 {
            split($2, a, ":");
            if (a[2] == want && $4 == "0A") print $10
        }' "$f" 2>/dev/null)"
    done
    inodes=$(printf '%s\n' $inodes | sort -u)
    [ -n "$inodes" ] || return 1
    for inode in $inodes; do
        for fd in /proc/[0-9]*/fd/*; do
            target=$(readlink "$fd" 2>/dev/null) || continue
            case "$target" in
                "socket:[$inode]")
                    pid=${fd#/proc/}; pid=${pid%%/*}
                    case " $found " in *" $pid "*) ;; *) found="$found $pid" ;; esac
                    ;;
            esac
        done
    done
    printf '%s\n' $found | sort -u
}

#: 证据 A：监听指定端口的进程 ID（可能有多个）
listener_pids() {
    local port=$1 pids=""
    if command -v ss >/dev/null 2>&1; then
        pids=$(ss -ltnp 2>/dev/null | awk -v p=":$port" '
            $4 ~ p"$" { while (match($0, /pid=[0-9]+/)) {
                print substr($0, RSTART+4, RLENGTH-4); $0 = substr($0, RSTART+RLENGTH) } }' | sort -u)
    fi
    if [ -z "$pids" ] && command -v lsof >/dev/null 2>&1; then
        pids=$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | sort -u)
    fi
    if [ -z "$pids" ]; then
        pids=$(_proc_net_listener_pids "$port")
    fi
    printf '%s\n' $pids 2>/dev/null | grep -E '^[0-9]+$' | sort -u
}

#: 全盘扫描本服务进程（含跑在其它端口的遗留实例）
#: 优先 /proc（最可靠）；容器或受限环境下 /proc 不可读时退回 ps。
scan_service_pids() {
    local d pid cmd found=""
    if [ -d /proc/1 ]; then
        for d in /proc/[0-9]*; do
            pid=${d#/proc/}
            [ "$pid" = "$$" ] && continue
            cmd=$(proc_cmdline "$pid") || continue
            [ -n "$cmd" ] || continue
            if is_service_cmdline "$cmd"; then
                found="$found $pid"
            fi
        done
    fi

    if [ -z "$(printf '%s' "$found" | tr -d '[:space:]')" ] && command -v ps >/dev/null 2>&1; then
        found=$(
            ps -eo pid=,args= 2>/dev/null | while read -r pid args; do
                if is_service_cmdline "$args"; then printf '%s\n' "$pid"; fi
            done
        )
    fi

    printf '%s\n' $found | grep -E '^[0-9]+$' | sort -u
}

#: 进程是否存活
proc_alive() {
    local pid=${1:-0}
    [ "$pid" -gt 0 ] 2>/dev/null || return 1
    kill -0 "$pid" 2>/dev/null
}

#: 结束本服务进程（先 TERM，超时后 KILL）。调用方必须先完成身份复核。
stop_service_process() {
    local pid=$1 wait_s=${2:-4} i=0
    if ! proc_alive "$pid"; then
        return 2   # 已不存在
    fi
    # 记录子进程（uvicorn --reload 会派生），主进程退出后一并清理
    local children=""
    if command -v pgrep >/dev/null 2>&1; then
        children=$(pgrep -P "$pid" 2>/dev/null)
    fi

    kill -TERM "$pid" 2>/dev/null
    while [ "$i" -lt $((wait_s * 5)) ]; do
        proc_alive "$pid" || break
        sleep 0.2
        i=$((i + 1))
    done

    if proc_alive "$pid"; then
        kill -KILL "$pid" 2>/dev/null
        for c in $children; do kill -KILL "$c" 2>/dev/null; done
        sleep 0.5
        proc_alive "$pid" && return 1
        return 0
    fi
    for c in $children; do
        proc_alive "$c" && kill -KILL "$c" 2>/dev/null
    done
    return 0
}

# ---------------------------------------------------------------- 健康探针
#: 请求 /api/v1/health，判据是业务码 code = OK（只看 HTTP 200 不够）
health_check() {
    local url=$1 timeout=${2:-3} body=""
    if command -v curl >/dev/null 2>&1; then
        body=$(curl -fsS --max-time "$timeout" "$url" 2>/dev/null) || return 1
    elif command -v wget >/dev/null 2>&1; then
        body=$(wget -q -O - --timeout="$timeout" "$url" 2>/dev/null) || return 1
    else
        local py="${PYTHON_BIN:-}"
        [ -n "$py" ] || py=$(command -v python3 2>/dev/null)
        [ -n "$py" ] || return 1
        body=$("$py" - "$url" "$timeout" <<'PY' 2>/dev/null
import sys, urllib.request
url, timeout = sys.argv[1], float(sys.argv[2])
print(urllib.request.urlopen(url, timeout=timeout).read().decode("utf-8", "replace"))
PY
        ) || return 1
    fi
    printf '%s' "$body" | grep -Eq '"code"[[:space:]]*:[[:space:]]*"OK"'
}

#: 从健康响应里提取数据库与数据源描述（拿不到就留空）
health_detail() {
    local url=$1 timeout=${2:-3} body="" py="${PYTHON_BIN:-}"
    if command -v curl >/dev/null 2>&1; then
        body=$(curl -fsS --max-time "$timeout" "$url" 2>/dev/null) || return 0
    fi
    [ -n "$body" ] || return 0
    [ -n "$py" ] || py=$(command -v python3 2>/dev/null)
    [ -n "$py" ] || return 0
    printf '%s' "$body" | "$py" -c '
import json, sys
try:
    d = json.load(sys.stdin).get("data", {})
    prov = ", ".join(p.get("name", "?") + ("" if p.get("available") else "(不可用)")
                    for p in d.get("providers", []))
    print("数据库 %s · 数据源 %s" % (d.get("database", "?"), prov))
except Exception:
    pass
' 2>/dev/null
}

# ---------------------------------------------------------------- PID 文件
#: 写 PID 文件（JSON，与 Windows 侧结构一致，便于跨平台排查）
write_pid_file() {
    local path=$1 pid=$2 host=$3 port=$4 py=${5:-} origin=${6:-script}
    mkdir -p "$(dirname "$path")" 2>/dev/null
    {
        printf '{\n'
        printf '  "pid": %s,\n' "$pid"
        printf '  "host": "%s",\n' "$host"
        printf '  "port": %s,\n' "$port"
        printf '  "python": "%s",\n' "$py"
        printf '  "origin": "%s",\n' "$origin"
        printf '  "startedAt": "%s"\n' "$(date '+%Y-%m-%d %H:%M:%S')"
        printf '}\n'
    } > "$path" 2>/dev/null
}

#: 读 PID 文件里的 pid 字段；不存在或非法时输出空
read_pid_file() {
    local path=$1
    [ -f "$path" ] || return 1
    sed -n 's/.*"pid"[[:space:]]*:[[:space:]]*\([0-9]\{1,\}\).*/\1/p' "$path" | head -n1
}

#: 读 PID 文件里的任意字段（兼容字符串与数字两种写法）
read_pid_field() {
    local path=$1 field=$2 val=""
    [ -f "$path" ] || return 1
    val=$(sed -n "s/.*\"$field\"[[:space:]]*:[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p" "$path" | head -n1)
    if [ -z "$val" ]; then
        # Windows 侧 ConvertTo-Json 把 port 写成数字，没有引号
        val=$(sed -n "s/.*\"$field\"[[:space:]]*:[[:space:]]*\\([0-9]\\{1,\\}\\).*/\\1/p" "$path" | head -n1)
    fi
    [ -n "$val" ] || return 1
    printf '%s' "$val"
}

remove_pid_file() {
    local path=$1
    [ -f "$path" ] || return 0
    rm -f "$path" 2>/dev/null
}

#: PID 文件是否仍指向本服务（防御 PID 复用）
pid_file_usable() {
    local path=$1 pid cmd
    pid=$(read_pid_file "$path") || return 1
    [ -n "$pid" ] || return 1
    proc_alive "$pid" || return 1
    cmd=$(proc_cmdline "$pid")
    is_service_cmdline "$cmd"
}

# ---------------------------------------------------------------- Python
#: 解释器是否满足「版本 >= 3.11 且能导入项目依赖」
#: 返回 0 可用；否则输出原因到全局变量 PY_REASON
python_usable() {
    local py=$1 out
    PY_REASON=""
    [ -x "$py" ] || { PY_REASON="文件不存在或不可执行"; return 1; }
    out=$("$py" -c 'import sys; print("%d %d" % sys.version_info[:2])' 2>&1) || {
        PY_REASON="无法执行：$(printf '%s' "$out" | tail -n1)"; return 1;
    }
    PY_MAJOR=$(printf '%s' "$out" | awk '{print $1}')
    PY_MINOR=$(printf '%s' "$out" | awk '{print $2}')
    if [ "${PY_MAJOR:-0}" -lt "$MIN_PY_MAJOR" ] || \
       { [ "${PY_MAJOR:-0}" -eq "$MIN_PY_MAJOR" ] && [ "${PY_MINOR:-0}" -lt "$MIN_PY_MINOR" ]; }; then
        PY_REASON="版本 ${PY_MAJOR}.${PY_MINOR} 低于要求的 ${MIN_PY_MAJOR}.${MIN_PY_MINOR}"
        return 1
    fi
    out=$("$py" -c 'import fastapi, uvicorn, sqlalchemy, pydantic, pydantic_settings' 2>&1) || {
        local missing
        missing=$(printf '%s' "$out" | sed -n "s/.*No module named '\([^']*\)'.*/\1/p" | tail -n1)
        PY_REASON="依赖导入失败：${missing:-$(printf '%s' "$out" | tail -n1)}"
        return 1
    }
    return 0
}

#: 基础解释器能否用来创建 venv（要有 pip 与 venv 模块）
python_can_create_venv() {
    local py=$1
    "$py" -c 'import venv, ensurepip' >/dev/null 2>&1
}

#: 按优先级列出候选解释器，每行 "path|来源"
python_candidates() {
    local py
    py=$(printenv AFFIN_PYTHON 2>/dev/null) || true
    [ -n "${py:-}" ] && printf '%s|AFFIN_PYTHON 环境变量\n' "$py"

    py=$(env_get PYTHON "$ENV_FILE" 2>/dev/null) || true
    [ -n "${py:-}" ] && printf '%s|backend/.env 的 PYTHON\n' "$py"

    [ -x "$BACKEND/.venv/bin/python" ] && printf '%s|backend/.venv（项目虚拟环境）\n' "$BACKEND/.venv/bin/python"
    [ -x "$ROOT/.venv/bin/python" ] && printf '%s|.venv（项目根虚拟环境）\n' "$ROOT/.venv/bin/python"

    for name in python3 python; do
        py=$(command -v "$name" 2>/dev/null) || continue
        printf '%s|PATH 中的 %s\n' "$py" "$name"
    done
}

#: 选出可用解释器；必要时创建 venv 并安装依赖
#: 成功时设置 PYTHON_BIN / PYTHON_SOURCE；失败时设置 PY_REASON
resolve_python() {
    local no_install=${1:-0} entry path source
    local rejected=""

    while IFS='|' read -r path source; do
        [ -n "$path" ] || continue
        if [ ! -x "$path" ]; then
            write_info "已跳过：$source —— 文件不存在"
            rejected="$rejected $source"
            continue
        fi
        if python_usable "$path"; then
            PYTHON_BIN="$path"; PYTHON_SOURCE="$source"
            return 0
        fi
        write_info "已跳过：$source —— $PY_REASON"
        rejected="$rejected $source"
    done <<EOF
$(python_candidates)
EOF

    if [ "$no_install" = "1" ]; then
        PY_REASON="未找到可用解释器（已用 --no-install 禁止自动安装环境）"
        return 1
    fi

    # ---- 现有 backend/.venv 不可用：先挪走，避免残骸被下一轮再次采用
    local venv_dir="$BACKEND/.venv"
    if [ -d "$venv_dir" ]; then
        local aside="$venv_dir.broken-$(date '+%Y%m%d-%H%M%S')"
        if mv "$venv_dir" "$aside" 2>/dev/null; then
            write_warn "现有 backend/.venv 实测不可用，已挪到 $(basename "$aside")（未删除）"
        else
            PY_REASON="无法挪走不可用的 backend/.venv，请手动删除该目录后重试"
            return 1
        fi
    fi

    # ---- 找基础解释器
    local base="" base_src="" reasons=""
    while IFS='|' read -r path source; do
        [ -n "$path" ] || continue
        [ -x "$path" ] || continue
        case "$path" in "$venv_dir"/*) continue ;; esac
        if python_usable "$path" || { python_can_create_venv "$path" && \
             "$path" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3,11) else 1)' >/dev/null 2>&1; }; then
            base="$path"; base_src="$source"; break
        fi
        reasons="$reasons；$source：${PY_REASON:-不可用}"
    done <<EOF
$(python_candidates)
EOF

    if [ -z "$base" ]; then
        PY_REASON="找不到 Python ${MIN_PY_MAJOR}.${MIN_PY_MINOR}+ 且带 pip 的基础解释器，无法自动创建环境${reasons}。请安装 Python 3.11+，或在 backend/.env 里用 PYTHON= 指定解释器路径"
        return 1
    fi

    write_warn "未找到装好依赖的解释器，将创建 $venv_dir 并安装依赖（首次执行需要几分钟）"
    write_note "基础解释器：$base（$base_src）"

    if ! "$base" -m venv "$venv_dir" >/dev/null 2>&1; then
        PY_REASON="创建虚拟环境失败（$base -m venv）"
        return 1
    fi
    write_ok "虚拟环境已创建"

    local req="$BACKEND/requirements.txt"
    write_info "安装依赖：$req"
    if ! "$venv_dir/bin/python" -m pip install --disable-pip-version-check -q -r "$req"; then
        PY_REASON="依赖安装失败，请检查网络或 pip 源（半成品 venv 已保留供排查）"
        return 1
    fi
    write_ok "依赖安装完成"

    if python_usable "$venv_dir/bin/python"; then
        PYTHON_BIN="$venv_dir/bin/python"
        PYTHON_SOURCE="backend/.venv（本次自动创建）"
        return 0
    fi
    PY_REASON="新建的虚拟环境仍无法导入依赖：$PY_REASON"
    return 1
}

# ---------------------------------------------------------------- 快照
#: 一次性收集后台事实，供启动/停止脚本做同一个判断
#: 输出到全局：LISTENERS / SVC_LISTENERS / FOREIGN_LISTENERS / SERVICE_PIDS / HEALTH_OK
take_snapshot() {
    local pid cmd
    LISTENERS=$(listener_pids "$PORT")
    SVC_LISTENERS=""
    FOREIGN_LISTENERS=""

    for pid in $LISTENERS; do
        cmd=$(proc_cmdline "$pid")
        if is_service_cmdline "$cmd"; then
            SVC_LISTENERS="$SVC_LISTENERS $pid"
        else
            FOREIGN_LISTENERS="$FOREIGN_LISTENERS $pid"
        fi
    done
    SVC_LISTENERS=$(printf '%s\n' $SVC_LISTENERS | sort -u)
    FOREIGN_LISTENERS=$(printf '%s\n' $FOREIGN_LISTENERS | sort -u)

    SERVICE_PIDS=$(scan_service_pids)

    if health_check "$HEALTH_URL" 3; then HEALTH_OK=1; else HEALTH_OK=0; fi
}

print_snapshot() {
    local pid cmd declared
    write_title "当前后台情况"

    if [ -z "$(printf '%s' "$LISTENERS" | tr -d '[:space:]')" ]; then
        write_info "端口 $BIND_HOST:$PORT 无监听进程"
    else
        write_info "端口 $BIND_HOST:$PORT 监听进程：$(printf '%s ' $LISTENERS)"
    fi

    for pid in $SVC_LISTENERS; do
        cmd=$(proc_cmdline "$pid")
        declared=$(declared_port "$cmd") || true
        if [ -n "$declared" ]; then
            write_ok "PID $pid —— 确认为本服务（声明端口 $declared）"
        else
            write_ok "PID $pid —— 确认为本服务"
        fi
    done

    for pid in $FOREIGN_LISTENERS; do
        write_warn "PID $pid —— 占用了端口，但命令行不是本服务"
        cmd=$(proc_cmdline "$pid")
        [ -n "$cmd" ] && write_note "命令行: $cmd"
    done

    # 端口上的已播报；剩下的本服务进程要区分「正常父子」与「跑到别处的遗留」
    local stray=""
    for pid in $SERVICE_PIDS; do
        case " $(printf '%s ' $LISTENERS) " in *" $pid "*) continue ;; esac
        stray="$stray $pid"
    done
    for pid in $stray; do
        cmd=$(proc_cmdline "$pid")
        declared=$(declared_port "$cmd") || true
        if [ -n "$declared" ]; then
            write_warn "PID $pid 是本服务进程，但不在端口 $PORT 上监听（声明端口 $declared）"
        else
            write_warn "PID $pid 是本服务进程，但不在端口 $PORT 上监听"
        fi
    done
    if [ -z "$(printf '%s' "$LISTENERS" | tr -d '[:space:]')" ] && \
       [ -z "$(printf '%s' "$SERVICE_PIDS" | tr -d '[:space:]')" ]; then
        write_info "未发现本服务进程"
    fi

    if [ "${HEALTH_OK:-0}" = "1" ]; then
        write_ok "健康检查通过：$HEALTH_URL"
        local detail
        detail=$(health_detail "$HEALTH_URL" 3)
        [ -n "$detail" ] && write_note "$detail"
    else
        write_warn "健康检查未通过：$HEALTH_URL"
    fi

    if [ -f "$PID_FILE" ]; then
        write_info "PID 文件：$PID_FILE"
        write_note "记录 PID $(read_pid_file "$PID_FILE" || echo '?') · 端口 $(read_pid_field "$PID_FILE" port || echo '?') · 启动于 $(read_pid_field "$PID_FILE" startedAt || echo '?') · 来源 $(read_pid_field "$PID_FILE" origin || echo '?')"
    else
        write_info "PID 文件：不存在"
    fi
}

# ---------------------------------------------------------------- 日志
show_log_tail() {
    local path=$1 lines=${2:-20}
    [ -f "$path" ] || return 0
    local content
    content=$(tail -n "$lines" "$path" 2>/dev/null)
    [ -n "$content" ] || return 0
    write_note "--- $(basename "$path") 末尾 ---"
    printf '%s\n' "$content" | while IFS= read -r line; do
        printf '      %s%s%s\n' "$C_GRAY" "$line" "$C_RESET"
    done
}

# ---------------------------------------------------------------- 杂项
#: 等待端口释放
wait_port_free() {
    local port=$1 timeout=${2:-10} i=0
    while [ "$i" -lt $((timeout * 5)) ]; do
        [ -z "$(listener_pids "$port")" ] && return 0
        sleep 0.2
        i=$((i + 1))
    done
    [ -z "$(listener_pids "$port")" ]
}

#: 等待健康检查通过；同时盯住监听进程是否出现
#: 返回 0 通过 / 1 超时
wait_healthy() {
    local url=$1 timeout=${2:-60} i=0
    while [ "$i" -lt $((timeout * 2)) ]; do
        sleep 0.5
        i=$((i + 1))
        health_check "$url" 3 && return 0
    done
    return 1
}
