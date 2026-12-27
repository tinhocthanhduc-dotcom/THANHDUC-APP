"""Sao lưu lên Drive: xóa hay hỏng file trên máy không được kéo theo bản trên Drive."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

GOC = Path(__file__).resolve().parent.parent
BASH = shutil.which('bash')
pytestmark = pytest.mark.skipif(BASH is None, reason='cần bash')

DOCKER = """#!/bin/bash
case "$*" in
  *pg_dump*) echo "database moi";;
  *tar*) echo "tep moi";;
  inspect*) exit 1;;
esac
"""
# rclone giả: Drive là một thư mục. Hiểu đúng các lệnh script dùng; lệnh khác (vd sync) thì báo lỗi.
RCLONE = """#!/bin/bash
echo "$*" >> "$NHAT_KY"
[ "$1" != "$HONG" ] || exit 1
case "$1" in
  copy)
    [ -d "$2" ] || { mkdir -p "$3"; exec cp "$2" "$3/"; }
    [[ "$*" == *--ignore-existing* ]] || exit 9
    cd "$2" && find . -type f ! -name '*.log' ! -name rclone-ok ! -name '*.tmp' | while read -r f; do
      [ -e "$3/$f" ] || { mkdir -p "$3/$(dirname "$f")"; cp "$f" "$3/$f"; }
    done;;
  delete) [ "$3" = --min-age ] || exit 9;;
  *) exit 9;;
esac
"""


@pytest.fixture
def chay(tmp_path):
    repo, bin_, may, drive = (tmp_path / x for x in ('repo', 'bin', 'may', 'drive'))
    (repo / 'deploy').mkdir(parents=True)
    (repo / 'scripts').mkdir()
    for ten in ('backup.sh', '_compose.sh'):
        shutil.copy(GOC / 'scripts' / ten, repo / 'scripts' / ten)
    bin_.mkdir()
    for ten, noi_dung in (('docker', DOCKER), ('rclone', RCLONE)):
        (bin_ / ten).write_text(noi_dung, encoding='utf-8', newline='\n')
        (bin_ / ten).chmod(0o755)
    may.mkdir()
    drive.mkdir()

    def _chay(hong=''):
        env = dict(os.environ, PATH=f'{bin_}{os.pathsep}{os.environ["PATH"]}', BACKUP_DIR=may.as_posix(),
                   RCLONE_REMOTE=drive.as_posix(), NHAT_KY=(tmp_path / 'lenh.txt').as_posix(), HONG=hong)
        return subprocess.run([BASH, 'scripts/backup.sh'], cwd=repo, env=env, capture_output=True, encoding='utf-8')

    _chay.may, _chay.drive, _chay.lenh = may, drive, tmp_path / 'lenh.txt'
    return _chay


def _ban_cu(chay):
    for goc in (chay.may, chay.drive):
        (goc / 'daily').mkdir()
        (goc / 'daily' / 'thanhduc-2026-01-02.dump').write_text('ban cu tot')
    return chay.may / 'daily' / 'thanhduc-2026-01-02.dump', chay.drive / 'daily' / 'thanhduc-2026-01-02.dump'


def test_xoa_tren_may_khong_xoa_tren_drive(chay):
    may, drive = _ban_cu(chay)
    may.unlink()
    kq = chay()
    assert kq.returncode == 0, kq.stderr
    assert drive.read_text() == 'ban cu tot'
    assert len(list((chay.drive / 'daily').glob('thanhduc-2*.dump'))) == 2
    assert (chay.may / 'rclone-ok').exists()
    assert not (chay.drive / 'rclone-ok').exists()


def test_file_cu_bi_sua_tren_may_khong_ghi_de_drive(chay):
    may, drive = _ban_cu(chay)
    may.write_text('bi ma doc ma hoa')
    assert chay().returncode == 0
    assert drive.read_text() == 'ban cu tot'


def test_chay_lai_trong_ngay_cap_nhat_ban_hom_nay(chay):
    assert chay().returncode == 0
    hom_nay = next((chay.drive / 'daily').glob('thanhduc-2*.dump'))
    hom_nay.write_text('ban luc truoc')
    assert chay().returncode == 0
    assert hom_nay.read_text().strip() == 'database moi'


def test_day_loi_thi_khong_danh_dau_va_khong_don(chay):
    assert chay(hong='copy').returncode != 0
    assert not (chay.may / 'rclone-ok').exists()
    assert 'delete' not in chay.lenh.read_text()


def test_don_loi_van_tinh_la_da_sao_luu(chay):
    kq = chay(hong='delete')
    assert kq.returncode == 0
    assert 'Chưa dọn được bản cũ trên Drive: daily' in kq.stdout
    assert (chay.may / 'rclone-ok').exists()
