import io
import os

from scripts.capped_log import run


def test_log_is_rotated_by_size_and_old_copies_are_capped(tmp_path):
    path = str(tmp_path / "logs" / "backend.log")
    line = b"x" * 99 + b"\n"
    run(io.BytesIO(line * 100), path, max_bytes=1000, backups=2)

    files = sorted(os.listdir(tmp_path / "logs"))
    assert files == ["backend.log", "backend.log.1", "backend.log.2"]
    for name in files:
        assert os.path.getsize(tmp_path / "logs" / name) <= 1000


def test_existing_log_is_appended_to(tmp_path):
    path = str(tmp_path / "backend.log")
    run(io.BytesIO(b"one\n"), path, max_bytes=1000, backups=2)
    run(io.BytesIO(b"two\n"), path, max_bytes=1000, backups=2)
    assert open(path, "rb").read() == b"one\ntwo\n"
