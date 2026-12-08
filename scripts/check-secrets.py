"""提交前敏感信息检查（pre-commit 用，零第三方依赖）。

用途:
    在 `git commit` 前扫描**已暂存**的内容，拦住三类东西：
      1. 不该入库的文件本身（.env / *.db / 日志 / 密钥文件 / 本机 AI 工作区）；
      2. 真实的 API Key、访问令牌、私钥块；
      3. 个人身份信息（本机 Windows 用户目录、私人邮箱）。

用法:
    python scripts/check-secrets.py            # 检查暂存区（pre-commit 默认）
    python scripts/check-secrets.py --all      # 检查全部已跟踪文件
    python scripts/check-secrets.py --hist     # 额外扫描历史提交（慢，用于审计）

退出码:
    0 = 通过（可能有 WARN）；1 = 发现 BLOCK 级问题，提交被阻止。

设计取舍:
    - 阈值定得偏保守（例如 key 长度 >= 20），是为了不把测试夹具里的
      `sk-test-xxxx`、`sk-example-xxxx` 误判成真实密钥，避免开发者为了
      绕过检查而习惯性 `--no-verify`；
    - 命中后只打印"文件:行号 + 命中类型"，**不回显命中的内容**，
      防止机密被复制到终端日志或粘贴到聊天里。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from typing import Iterable, List, Tuple

# --------------------------------------------------------------------- 规则

#: 不允许入库的路径（正则作用于仓库相对路径）
BLOCKED_PATHS: Tuple[Tuple[str, str], ...] = (
    (r"(^|/)\.env$", "本机环境变量文件"),
    (r"(^|/)\.env\.(?!example)", "本机环境变量文件（变体）"),
    (r"\.(db|sqlite|sqlite3)(-wal|-shm)?$", "SQLite 数据库"),
    (r"\.log$", "运行日志"),
    (r"(^|/)\.run/", "运行时 PID/状态"),
    (r"(^|/)\.workbuddy/", "本机 AI 工作区（含对话记录）"),
    (r"\.(pem|p12|pfx|jks|keystore)$", "证书/密钥库"),
    (r"(^|/)id_(rsa|ed25519|ecdsa)$", "SSH 私钥"),
    (r"(^|/)\.npmrc$", "可能含 registry 令牌"),
    (r"(^|/)\.netrc$", "可能含登录凭据"),
)

#: 内容规则：(名称, 正则, 级别)。级别 BLOCK 阻止提交，WARN 仅提示。
CONTENT_RULES: Tuple[Tuple[str, "re.Pattern[str]", str], ...] = (
    ("OpenAI 风格 API Key", re.compile(r"sk-[A-Za-z0-9_\-]{20,}"), "BLOCK"),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}"), "BLOCK"),
    ("私钥块", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "BLOCK"),
    ("长访问令牌", re.compile(r"Bearer [A-Za-z0-9_\-\.]{24,}"), "BLOCK"),
    ("疑似真实口令", re.compile(r"(?i)(password|passwd|pwd|secret)\s*[:=]\s*[\"']([^\"']{10,})[\"']"), "WARN"),
    ("本机用户目录", re.compile(r"[A-Za-z]:\\\\?Users\\\\?[A-Za-z0-9_.\-]+"), "WARN"),
    ("私人邮箱", re.compile(r"[A-Za-z0-9._%+\-]+@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})"), "WARN"),
)

#: 允许出现的邮箱域名（开源库自带、公开示例）
EMAIL_ALLOW = {
    "example.com", "example.org", "test.com", "localhost",
    "users.noreply.github.com", "anthropic.com", "openai.com",
}

#: 允许出现的公开默认口令（写在代码里作为初始值，但必须在部署时修改）
PASSWORD_ALLOW = {
    "Admin@123456",      # config 默认初始管理员口令，启动守卫强制部署方修改
    "Vip@12345678",
    "User@12345678",
    "Vip@12345678x",
    "TestOnly#Admin2026",  # tests/conftest.py 测试夹具
    "Another#Passw0rd",    # test_config_db.py 校验「自定义口令可通过」
    "super-secret",        # test_db_admin_service.py 假口令
    "p@ss:word#1",         # test_db_url.py URL 编码用例
    "TopSecret1",          # test_transfer.py 假口令
}

#: 第三方原样引入的目录：库文件里带作者联系邮箱属正常，不做邮箱检查
VENDOR_PREFIXES = ("frontend/vendor/", "frontend/node_modules/", "node_modules/")


def git(*args: str) -> str:
    """执行 git 命令并返回 stdout（失败返回空串）。"""
    try:
        return subprocess.run(
            ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def staged_files() -> List[str]:
    out = git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    return [line.strip() for line in out.splitlines() if line.strip()]


def tracked_files() -> List[str]:
    out = git("ls-files")
    return [line.strip() for line in out.splitlines() if line.strip()]


def staged_content(path: str) -> str:
    """读暂存版本内容（而不是工作区，避免两者不一致时漏检）。"""
    return git("show", ":" + path)


def iter_lines(text: str) -> Iterable[Tuple[int, str]]:
    for index, line in enumerate(text.splitlines(), start=1):
        yield index, line


def check_path(path: str) -> List[Tuple[str, str, int, str]]:
    """路径级检查。"""
    issues = []
    for pattern, reason in BLOCKED_PATHS:
        if re.search(pattern, path):
            issues.append(("BLOCK", reason, 0, path))
    return issues


def check_content(path: str, text: str) -> List[Tuple[str, str, int, str]]:
    """内容级检查；命中只报类型与位置，不回显原文。"""
    issues = []
    for name, pattern, level in CONTENT_RULES:
        for lineno, line in iter_lines(text):
            match = pattern.search(line)
            if not match:
                continue
            if name == "私人邮箱":
                if path.startswith(VENDOR_PREFIXES):
                    continue
                domain = match.group(1).lower()
                if domain in EMAIL_ALLOW or domain.endswith(".local"):
                    continue
            if name == "疑似真实口令":
                # 直接取正则捕获的引号内值。按 = / : 切行在
                # `f(host=..., password="x")` 这类多参数调用上会切错位置。
                value = match.group(2)
                if value in PASSWORD_ALLOW:
                    continue
            issues.append((level, name, lineno, path))
    return issues


def report(issues: List[Tuple[str, str, int, str]]) -> int:
    blocks = [i for i in issues if i[0] == "BLOCK"]
    warns = [i for i in issues if i[0] == "WARN"]
    if not issues:
        print("[check-secrets] 通过：未发现密钥或个人信息的可疑内容。")
        return 0
    for level, name, lineno, path in blocks:
        where = f"{path}:{lineno}" if lineno else path
        print(f"[BLOCK] {where} —— {name}")
    for level, name, lineno, path in warns:
        where = f"{path}:{lineno}" if lineno else path
        print(f"[WARN ] {where} —— {name}")
    if blocks:
        print("\n提交已阻止。请把上述内容从暂存区移除（git restore --staged <file>）")
        print("或改为从 .env / 环境变量读取；密钥请放管理后台（加密入库），不要写进代码。")
        return 1
    print("\n仅 WARN：请人工确认上面几处是否属于公开示例值，确认后可继续提交。")
    return 0


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="提交前敏感信息检查")
    parser.add_argument("--all", action="store_true", help="检查全部已跟踪文件")
    parser.add_argument("--hist", action="store_true", help="额外扫描全部历史提交")
    args = parser.parse_args(argv)

    issues: List[Tuple[str, str, int, str]] = []

    if args.all:
        for path in tracked_files():
            issues.extend(check_path(path))
            if not any(p == path and lvl == "BLOCK" for lvl, _n, _l, p in issues):
                issues.extend(check_content(path, git("show", ":" + path)))
    else:
        files = staged_files()
        if not files:
            print("[check-secrets] 暂存区为空，跳过。")
            return 0
        for path in files:
            issues.extend(check_path(path))
            if any(p == path and lvl == "BLOCK" for lvl, _n, _l, p in issues):
                continue  # 整个文件不该入库，不必再扫内容
            issues.extend(check_content(path, staged_content(path)))

    if args.hist:
        print("[check-secrets] 扫描历史提交（可能较慢）…")
        commits = git("rev-list", "--all").split()
        for index, commit in enumerate(commits, start=1):
            names = git("ls-tree", "-r", "--name-only", commit).splitlines()
            for path in names:
                if not path:
                    continue
                for level, reason, _l, p in check_path(path):
                    issues.append((level, reason + "（历史 " + commit[:8] + "）", 0, p))
            if index % 20 == 0:
                print(f"  已扫描 {index}/{len(commits)} 个提交")

    return report(issues)


if __name__ == "__main__":
    sys.exit(main())
