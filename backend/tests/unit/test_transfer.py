"""备份传输：本地目录、FTP、TFTP 报文、错误信息脱敏。"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from app.util import transfer
from app.util.transfer import TransferError, TransferTarget, probe, prune_local, upload


class TestLocal:
    def test_upload_copies_file(self, tmp_path) -> None:
        source = tmp_path / "a.zip"
        source.write_bytes(b"hello")
        target = TransferTarget(kind="local", local_dir=str(tmp_path / "out"))
        location = upload(target, source)
        assert Path(location).read_bytes() == b"hello"

    def test_probe_creates_and_cleans(self, tmp_path) -> None:
        target = TransferTarget(kind="local", local_dir=str(tmp_path / "new"))
        assert "可写" in probe(target)
        assert (tmp_path / "new").is_dir()
        assert not list((tmp_path / "new").glob(".affin-write-test"))

    def test_probe_reports_unwritable(self, tmp_path) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("x", encoding="utf-8")
        target = TransferTarget(kind="local", local_dir=str(blocker / "sub"))
        with pytest.raises(TransferError):
            probe(target)

    def test_prune_keeps_newest(self, tmp_path) -> None:
        for i in range(5):
            p = tmp_path / f"affin-backup-{i}.zip"
            p.write_bytes(b"x")
            p.touch()
            import os
            os.utime(p, (1000 + i, 1000 + i))
        removed = prune_local(tmp_path, keep=2)
        assert len(removed) == 3
        assert sorted(p.name for p in tmp_path.glob("*.zip")) == [
            "affin-backup-3.zip", "affin-backup-4.zip",
        ]


class _FakeFTP:
    """最小 FTP 替身：记录调用顺序，不建立连接。"""

    instances: list["_FakeFTP"] = []

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.stored = b""
        _FakeFTP.instances.append(self)

    def connect(self, host, port, timeout=0):
        self.calls.append(f"connect:{host}:{port}")

    def login(self, user, password):
        self.calls.append(f"login:{user}")

    def voidcmd(self, cmd):
        self.calls.append(cmd)
        return "200"

    def cwd(self, path):
        self.calls.append(f"cwd:{path}")

    def mkd(self, path):
        self.calls.append(f"mkd:{path}")

    def storbinary(self, cmd, handle, blocksize=8192):
        self.calls.append(cmd)
        self.stored = handle.read()

    def pwd(self):
        return "/backup"

    def quit(self):
        self.calls.append("quit")

    def close(self):
        self.calls.append("close")


class TestFTP:
    def test_upload_creates_dir_and_stores(self, tmp_path, monkeypatch) -> None:
        _FakeFTP.instances.clear()
        source = tmp_path / "b.zip"
        source.write_bytes(b"data-123")
        monkeypatch.setattr(transfer.ftplib, "FTP", _FakeFTP)
        target = TransferTarget(kind="ftp", host="10.0.0.5", user="u", password="p", path="/backup")
        location = upload(target, source)
        fake = _FakeFTP.instances[0]
        assert "connect:10.0.0.5:21" in fake.calls
        assert "cwd:backup" in fake.calls
        assert "STOR b.zip" in fake.calls
        assert fake.stored == b"data-123"
        assert location == "ftp://10.0.0.5:21/backup/b.zip"

    def test_error_hides_password(self, tmp_path, monkeypatch) -> None:
        class Boom(_FakeFTP):
            def login(self, user, password):
                raise RuntimeError(f"bad password {password}")

        monkeypatch.setattr(transfer.ftplib, "FTP", Boom)
        source = tmp_path / "c.zip"
        source.write_bytes(b"x")
        target = TransferTarget(kind="ftp", host="h", user="u", password="TopSecret1")
        with pytest.raises(TransferError) as exc:
            upload(target, source)
        assert "TopSecret1" not in str(exc.value)
        assert "******" in str(exc.value)


class _FakeSocket:
    """按最后发出的包回 ACK 的 UDP 替身。"""

    def __init__(self, *_a, **_k) -> None:
        self.sent: list[bytes] = []
        self._last = b""

    def settimeout(self, _t):
        pass

    def sendto(self, data, _addr):
        self._last = data
        self.sent.append(data)

    def recvfrom(self, _n):
        if struct.unpack("!H", self._last[:2])[0] == 2:  # WRQ
            return struct.pack("!HH", 4, 0), ("host", 69)
        block = struct.unpack("!H", self._last[2:4])[0]
        return struct.pack("!HH", 4, block), ("host", 69)

    def close(self):
        pass


class TestTFTP:
    def test_upload_splits_blocks(self, tmp_path, monkeypatch) -> None:
        payload = b"a" * (512 * 2 + 10)
        source = tmp_path / "big.zip"
        source.write_bytes(payload)
        sock = _FakeSocket()
        monkeypatch.setattr(transfer.socket, "socket", lambda *a, **k: sock)
        target = TransferTarget(kind="tftp", host="10.1.1.1", path="backup")
        location = upload(target, source)
        wrq = sock.sent[0]
        assert struct.unpack("!H", wrq[:2])[0] == 2
        assert wrq[2:].startswith(b"backup/big.zip\x00octet")
        data_packets = [p for p in sock.sent if struct.unpack("!H", p[:2])[0] == 3]
        assert len(data_packets) == 3
        assert len(data_packets[-1]) == 2 + 2 + 10
        assert location == "tftp://10.1.1.1:69/backup/big.zip"

    def test_error_packet_raises(self, tmp_path, monkeypatch) -> None:
        class ErrSock(_FakeSocket):
            def recvfrom(self, _n):
                return struct.pack("!H", 5) + b"\x00\x02" + b"denied\x00", ("h", 69)

        monkeypatch.setattr(transfer.socket, "socket", lambda *a, **k: ErrSock())
        source = tmp_path / "d.zip"
        source.write_bytes(b"x")
        with pytest.raises(TransferError):
            upload(TransferTarget(kind="tftp", host="h"), source)


class TestGuards:
    def test_missing_file(self, tmp_path) -> None:
        with pytest.raises(TransferError):
            upload(TransferTarget(kind="local", local_dir=str(tmp_path)), tmp_path / "nope.zip")

    def test_unknown_kind(self, tmp_path) -> None:
        source = tmp_path / "e.zip"
        source.write_bytes(b"x")
        with pytest.raises(TransferError):
            upload(TransferTarget(kind="rsync"), source)

    def test_smb_requires_share(self, tmp_path) -> None:
        source = tmp_path / "f.zip"
        source.write_bytes(b"x")
        with pytest.raises(TransferError):
            upload(TransferTarget(kind="smb", host="h", path=""), source)
