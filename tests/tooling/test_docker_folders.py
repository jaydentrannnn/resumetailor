"""docker-compose.yml on Linux: the app can write the folders Docker made for it."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_the_app_starts_after_its_folders_are_ready():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    app, folders = services["app"], services["folders"]
    assert app["volumes"] == folders["volumes"]
    assert app["depends_on"]["folders"]["condition"] == "service_completed_successfully"
    assert app["user"] == ":".join(folders["command"][2:])


@pytest.mark.skipif(sys.platform != "linux" or os.geteuid() != 0, reason="Root on Linux")
def test_only_files_of_root_are_given_to_the_app(tmp_path):
    def run():
        return subprocess.run(
            ["sh", ROOT / "scripts/own_folders.sh", "1000", "1000"], cwd=tmp_path,
            capture_output=True, text=True,
        )

    tmp_path.chmod(0o755)
    for name in ("data", "templates", "output"):
        (tmp_path / name).mkdir()
    old = tmp_path / "output/jobs"
    old.mkdir()
    outside = tmp_path / "outside"
    outside.touch()
    (tmp_path / "data/link").symlink_to(outside)
    (tmp_path / "data/theirs").touch()
    os.chown(tmp_path / "data/theirs", 1001, 1001)
    done = run()
    assert done.returncode == 0, done.stderr
    assert (old.stat().st_uid, outside.stat().st_uid) == (1000, 0)
    assert (tmp_path / "data/theirs").stat().st_uid == 1001

    os.chown(tmp_path / "data", 1001, 1002)
    refused = run()
    assert refused.returncode == 1 and "APP_UID=1001 and APP_GID=1002" in refused.stderr
    assert (tmp_path / "data").stat().st_uid == 1001
