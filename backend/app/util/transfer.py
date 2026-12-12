"""备份包传输：本地目录 / FTP(S) / SFTP / TFTP / SMB(Samba)。

设计:
    所有协议都收敛到 ``upload()`` + ``probe()`` 两个入口，备份服务只关心
    "传上去、传得通"，不关心具体协议细节；新增协议只改本文件。

约定:
    - 目标为空/不合法时抛 ``TransferError``，消息可直接展示给管理员（已抹密码）；
    - 远端目录不存在时尽量自动创建（SFTP 逐级），FTP/TFTP/SMB 依赖服务端已存在；
    - 单文件整包上传，不做分片重传（备份包通常几十 MB 以内）。
"""

from __future__ import annotations

import ftplib
import os
import shutil
import socket
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.config import BACKEND_ROOT

#: 各协议默认端口
DEFAULT_PORTS = {"ftp": 21, "sftp": 22, "tftp": 69, "smb": 445}

#: TFTP 固定块大小（不协商 blksize，避免 OACK 分支）
_TFTP_BLOCK = 512


class TransferError(RuntimeError):
    """传输失败；消息面向管理员，已脱敏。"""


@dataclass
class TransferTarget:
    """一次传输的目标描述。"""

    kind: str = "local"
    local_dir: str = "./backups"
    host: str = ""
    port: int = 0
    user: str = ""
    password: str = ""
    path: str = ""
    secure: bool = False

    def real_port(self) -> int:
        """端口：0 表示用协议默认值。"""
        return self.port or DEFAULT_PORTS.get(self.kind, 0)

    def local_path(self) -> Path:
        """本地目录的绝对路径（相对路径基于 backend 目录）。"""
        raw = Path(self.local_dir or "./backups")
        return raw if raw.is_absolute() else (BACKEND_ROOT / raw).resolve()


def _clean(exc: Exception, password: str) -> str:
    """异常消息脱敏。"""
    msg = str(exc) or exc.__class__.__name__
    if password:
        msg = msg.replace(password, "******")
    return f"{exc.__class__.__name__}: {msg}"[:300]


# --------------------------------------------------------------------------- 本地


def _upload_local(target: TransferTarget, local_file: Path, name: str) -> str:
    folder = target.local_path()
    created = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if created:
        # 备份包含密钥，目录只给自己看；已存在的目录不动用户的权限设置
        try:
            folder.chmod(0o700)
        except OSError:
            pass
    dest = folder / name
    shutil.copy2(local_file, dest)
    return str(dest)


# --------------------------------------------------------------------------- FTP


def _ftp_connect(target: TransferTarget):
    port = target.real_port()
    if target.secure:
        client = ftplib.FTP_TLS()
        client.connect(target.host, port, timeout=15)
        client.login(target.user, target.password)
        client.prot_p()
        return client
    client = ftplib.FTP()
    client.connect(target.host, port, timeout=15)
    client.login(target.user, target.password)
    return client


def _ensure_ftp_dir(client, path: str) -> None:
    """逐级 cwd，不存在则创建（部分服务端禁止 MKD，失败时保留原目录）。"""
    if not path:
        return
    for part in [p for p in path.replace("\\", "/").split("/") if p]:
        try:
            client.cwd(part)
        except ftplib.error_perm:
            client.mkd(part)
            client.cwd(part)


def _upload_ftp(target: TransferTarget, local_file: Path, name: str) -> str:
    client = _ftp_connect(target)
    try:
        client.voidcmd("TYPE I")
        _ensure_ftp_dir(client, target.path)
        with local_file.open("rb") as handle:
            client.storbinary(f"STOR {name}", handle, blocksize=64 * 1024)
    finally:
        try:
            client.quit()
        except Exception:  # noqa: BLE001 - 关闭失败不影响结果
            client.close()
    remote_dir = "/".join(p for p in target.path.replace("\\", "/").split("/") if p)
    remote = f"{remote_dir}/{name}" if remote_dir else name
    return f"ftp://{target.host}:{target.real_port()}/{remote}"


# --------------------------------------------------------------------------- SFTP


def _sftp_client(target: TransferTarget):
    import paramiko

    transport = paramiko.Transport((target.host, target.real_port()))
    transport.banner_timeout = 15
    transport.connect(username=target.user, password=target.password)
    return transport, paramiko.SFTPClient.from_transport(transport)


def _ensure_sftp_dir(client, path: str) -> None:
    if not path:
        return
    current = ""
    for part in [p for p in path.replace("\\", "/").split("/") if p]:
        current += "/" + part
        try:
            client.stat(current)
        except IOError:
            client.mkdir(current)


def _upload_sftp(target: TransferTarget, local_file: Path, name: str) -> str:
    transport, client = _sftp_client(target)
    try:
        _ensure_sftp_dir(client, target.path)
        remote = "/".join([target.path.strip("/"), name]).lstrip("/") if target.path else name
        client.put(str(local_file), remote)
    finally:
        client.close()
        transport.close()
    return f"sftp://{target.host}:{target.real_port()}/{remote}"


# --------------------------------------------------------------------------- TFTP


def _tftp_upload(target: TransferTarget, data: bytes, name: str) -> None:
    """RFC 1350 写请求（octet 模式，512 字节块）。"""
    remote = "/".join([target.path.strip("/"), name]).lstrip("/") if target.path else name
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(6)
    try:
        wrq = struct.pack("!H", 2) + remote.encode("utf-8") + b"\0" + b"octet" + b"\0"
        sock.sendto(wrq, (target.host, target.real_port()))

        def wait_ack(expect_block: int) -> None:
            for _ in range(3):
                packet, _addr = sock.recvfrom(1024)
                opcode = struct.unpack("!H", packet[:2])[0]
                if opcode == 5:  # ERROR
                    raise TransferError(packet[4:-1].decode("utf-8", "replace") or "TFTP 服务端拒绝写入")
                if opcode == 4 and struct.unpack("!H", packet[2:4])[0] == expect_block:
                    return
            raise TransferError("TFTP 未收到确认（超时）")

        wait_ack(0)
        block = 1
        offset = 0
        while True:
            chunk = data[offset: offset + _TFTP_BLOCK]
            packet = struct.pack("!HH", 3, block) + chunk
            for attempt in range(3):
                sock.sendto(packet, (target.host, target.real_port()))
                try:
                    wait_ack(block)
                    break
                except socket.timeout:
                    if attempt == 2:
                        raise TransferError("TFTP 数据块重传 3 次仍超时") from None
            offset += _TFTP_BLOCK
            if len(chunk) < _TFTP_BLOCK:
                break
            block = (block + 1) % 65536
    finally:
        sock.close()


def _upload_tftp(target: TransferTarget, local_file: Path, name: str) -> str:
    size = local_file.stat().st_size
    # 512 字节块 × 65535 个块 ≈ 32MB；再大块号会回绕，多数服务端直接失败
    if size > _TFTP_BLOCK * 65535:
        raise TransferError(
            f"TFTP 单文件上限约 32MB（当前 {size // 1024 // 1024}MB），请改用 FTP/SFTP 或缩小备份范围"
        )
    _tftp_upload(target, local_file.read_bytes(), name)
    remote = "/".join([target.path.strip("/"), name]).lstrip("/") if target.path else name
    return f"tftp://{target.host}:{target.real_port()}/{remote}"


# --------------------------------------------------------------------------- SMB


def _smb_unc(target: TransferTarget, name: str) -> str:
    share = (target.path or "").replace("/", "\\").strip("\\")
    if not share:
        raise TransferError("SMB 需要填写共享名，例如 share 或 share\\sub")
    return "\\\\" + target.host + "\\" + share + "\\" + name


def _smb_session(target: TransferTarget):
    import smbclient

    smbclient.register_session(
        target.host, username=target.user or None, password=target.password or None,
        port=target.real_port(),
    )
    return smbclient


def _upload_smb(target: TransferTarget, local_file: Path, name: str) -> str:
    # 先校验共享名，避免地址不完整时还去建连接
    unc = _smb_unc(target, name)
    smbclient = _smb_session(target)
    with smbclient.open_file(unc, mode="wb") as remote:
        remote.write(local_file.read_bytes())
    return "smb:" + unc


# --------------------------------------------------------------------------- 对外


def upload(target: TransferTarget, local_file: Path, name: Optional[str] = None) -> str:
    """把本地文件传到目标位置。

    Args:
        target: 目标描述。
        local_file: 本地文件路径。
        name: 远端文件名，默认沿用本地文件名。

    Returns:
        实际落点（本地绝对路径或协议 URL），用于备份记录展示。

    Raises:
        TransferError: 传输失败（消息已脱敏，可直接回前端）。
    """
    local_file = Path(local_file)
    if not local_file.is_file():
        raise TransferError(f"待上传文件不存在: {local_file.name}")
    fname = name or local_file.name
    try:
        if target.kind == "local":
            return _upload_local(target, local_file, fname)
        if target.kind == "ftp":
            return _upload_ftp(target, local_file, fname)
        if target.kind == "sftp":
            return _upload_sftp(target, local_file, fname)
        if target.kind == "tftp":
            return _upload_tftp(target, local_file, fname)
        if target.kind == "smb":
            return _upload_smb(target, local_file, fname)
    except TransferError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转成可展示错误
        raise TransferError(_clean(exc, target.password)) from exc
    raise TransferError(f"不支持的备份目标: {target.kind}")


def probe(target: TransferTarget) -> str:
    """测试目标是否可用，返回一句人话描述。

    Args:
        target: 目标描述。

    Returns:
        成功描述，例如 ``FTP 登录成功，当前目录 /backup``。

    Raises:
        TransferError: 不可用。
    """
    if target.kind == "local":
        folder = target.local_path()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe_file = folder / ".affin-write-test"
            probe_file.write_text("ok", encoding="utf-8")
            probe_file.unlink()
        except OSError as exc:
            raise TransferError(_clean(exc, target.password)) from exc
        return f"本地目录可写：{folder}"
    if not target.host:
        raise TransferError("未填写远端地址")

    try:
        if target.kind == "ftp":
            client = _ftp_connect(target)
            try:
                return f"FTP 登录成功，当前目录 {client.pwd()}"
            finally:
                try:
                    client.quit()
                except Exception:  # noqa: BLE001
                    client.close()
        if target.kind == "sftp":
            transport, client = _sftp_client(target)
            try:
                return f"SFTP 登录成功，当前目录 {client.normalize('.')}"
            finally:
                client.close()
                transport.close()
        if target.kind == "tftp":
            # TFTP 无握手，只能校验地址解析与端口可达性
            socket.getaddrinfo(target.host, target.real_port(), proto=socket.IPPROTO_UDP)
            return "TFTP 地址可解析（UDP 无握手，实际写入时才能确认服务端权限）"
        if target.kind == "smb":
            smbclient = _smb_session(target)
            share = (target.path or "").replace("/", "\\").strip("\\").split("\\")[0]
            if not share:
                raise TransferError("SMB 需要填写共享名")
            smbclient.listdir("\\\\" + target.host + "\\" + share)
            return f"SMB 认证成功，共享 {share} 可访问"
    except TransferError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TransferError(_clean(exc, target.password)) from exc
    raise TransferError(f"不支持的备份目标: {target.kind}")


def prune_local(folder: Path, keep: int, prefix: str = "affin-backup-") -> list[str]:
    """删除超出保留份数的旧备份，返回被删文件名。

    Args:
        folder: 备份目录。
        keep: 保留份数（>=1）。
        prefix: 文件名前缀，只清理自己生成的包。

    Returns:
        被删除的文件名列表（新 → 旧排序后从尾部删）。
    """
    if keep < 1 or not folder.is_dir():
        return []
    files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.name.startswith(prefix)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = []
    for path in files[keep:]:
        try:
            os.remove(path)
            removed.append(path.name)
        except OSError:
            continue
    return removed
