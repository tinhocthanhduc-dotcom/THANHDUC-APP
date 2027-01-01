"""scripts/tu-cap-nhat.sh (08/12/2026): Z2 tự cập nhật khi main có bản mới, sao lưu trước, lỗi thì tự quay lại.

Chạy script thật trên hai repo git tạm (origin + máy chủ) với lệnh docker giả, không cần Docker hay database.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

DOCKER_GIA = r'''#!/usr/bin/env bash
echo "$*" >> "$FAKE_DIR/docker.log"
case "$*" in
  *pg_dump*) echo DUMP ;;
  *alembic_version*) cat "$FAKE_DIR/rev" ;;
  *" build"*) exit "${FAKE_BUILD_RC:-0}" ;;
  *" up -d"*) if [ -f MIGRATION ]; then cat MIGRATION > "$FAKE_DIR/rev"; fi ;;
  *"exec -T api python"*) [ ! -f HONG ]; exit $? ;;
  *"alembic current"*) echo "r (head)" ;;
  *pg_restore*) cat > /dev/null; echo r1 > "$FAKE_DIR/rev" ;;
esac
exit 0
'''


def _git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def may(tmp_path):
    if not shutil.which('flock'):
        pytest.skip('cần flock (util-linux)')
    origin = tmp_path / 'origin'
    (origin / 'scripts').mkdir(parents=True)
    for f in ('tu-cap-nhat.sh', '_compose.sh', 'canh_may.py'):
        shutil.copy(ROOT / 'scripts' / f, origin / 'scripts' / f)
    _git(origin, 'init', '-q', '-b', 'main')
    _git(origin, '-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '.')
    _git(origin, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'Bản đầu')
    clone = tmp_path / 'may'
    _git(tmp_path, 'clone', '-q', str(origin), str(clone))
    fake = tmp_path / 'fake'
    (fake / 'bin').mkdir(parents=True)
    (fake / 'bin' / 'docker').write_text(DOCKER_GIA)
    (fake / 'bin' / 'docker').chmod(0o755)
    (fake / 'rev').write_text('r1')
    return {'origin': origin, 'clone': clone, 'fake': fake, 'tmp': tmp_path}


def _commit(m, ten, files):
    for p, nd in files.items():
        (m['origin'] / p).write_text(nd)
    _git(m['origin'], 'add', '.')
    _git(m['origin'], '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', ten)
    return _git(m['origin'], 'rev-parse', 'HEAD')


def _chay(m, *args, **env_them):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('CANH_MAY_', 'TD_ZALO', 'TU_CAP_NHAT_', 'BACKUP_DIR'))}
    env.update({'PATH': f"{m['fake'] / 'bin'}:{env['PATH']}", 'HOME': str(m['tmp']), 'FAKE_DIR': str(m['fake']),
                'BACKUP_DIR': str(m['tmp'] / 'bk'), 'TU_CAP_NHAT_CHO_GIAY': '3', 'TU_CAP_NHAT_DIA_GB': '0'})
    env.update(env_them)
    r = subprocess.run(['bash', str(m['clone'] / 'scripts' / 'tu-cap-nhat.sh'), *args],
                       capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr


def _docker_log(m):
    p = m['fake'] / 'docker.log'
    return p.read_text() if p.exists() else ''


def test_khong_co_ban_moi_thi_khong_lam_gi(may):
    rc, out = _chay(may, '--ngay')
    assert rc == 0
    assert _docker_log(may) == ''


def test_ngoai_khung_gio_thi_thoat_ngay(may):
    _commit(may, 'Tính năng mới', {'a.txt': '1'})
    rc, _ = _chay(may, TU_CAP_NHAT_GIO='00:00-00:00')
    assert rc == 0
    assert _docker_log(may) == ''
    assert not (may['clone'] / 'a.txt').exists()


def test_xem_chi_bao_khong_cap_nhat(may):
    _commit(may, 'Tính năng mới', {'a.txt': '1'})
    rc, out = _chay(may, '--xem')
    assert rc == 0 and 'Có bản mới' in out and '• Tính năng mới' in out
    assert not (may['clone'] / 'a.txt').exists()


def test_cap_nhat_thanh_cong_co_sao_luu_va_bao_zalo(may):
    moi = _commit(may, 'Thêm nút in', {'a.txt': '1', 'MIGRATION': 'r2'})
    rc, out = _chay(may, '--ngay')
    assert rc == 0, out
    assert _git(may['clone'], 'rev-parse', 'HEAD') == moi
    log = _docker_log(may)
    assert log.index('pg_dump') < log.index(' build') < log.index(' up -d')
    assert len(list((may['tmp'] / 'bk' / 'truoc-cap-nhat').glob('thanhduc-*.dump'))) == 1
    assert '✅' in out and '• Thêm nút in' in out
    assert 'pg_restore' not in log


def test_build_loi_thi_tra_code_cu_va_khong_bat(may):
    cu = _git(may['clone'], 'rev-parse', 'HEAD')
    _commit(may, 'Bản hỏng', {'a.txt': '1'})
    rc, out = _chay(may, '--ngay', FAKE_BUILD_RC='1')
    assert rc == 1
    assert _git(may['clone'], 'rev-parse', 'HEAD') == cu
    assert ' up -d' not in _docker_log(may)
    assert 'dựng (build) bị lỗi' in out


def test_app_khong_len_thi_quay_lai_va_khoi_phuc_db(may):
    cu = _git(may['clone'], 'rev-parse', 'HEAD')
    moi = _commit(may, 'Bản hỏng', {'HONG': '1', 'MIGRATION': 'r2'})
    rc, out = _chay(may, '--ngay')
    assert rc == 1, out
    assert _git(may['clone'], 'rev-parse', 'HEAD') == cu
    log = _docker_log(may)
    assert 'DROP DATABASE' in log and 'pg_restore' in log
    assert (may['fake'] / 'rev').read_text().strip() == 'r1'
    assert 'TỰ QUAY LẠI' in out and 'trả về bản sao lưu' in out
    assert (may['tmp'] / '.thanhduc-cap-nhat-ban-loi').read_text().strip() == moi
    # Lần cron sau: cùng bản lỗi thì không thử lại.
    (may['fake'] / 'docker.log').unlink()
    rc, _ = _chay(may, TU_CAP_NHAT_GIO='00:00-23:59')
    assert rc == 0 and _docker_log(may) == ''


def test_app_khong_len_nhung_db_khong_doi_thi_khong_khoi_phuc(may):
    _commit(may, 'Bản hỏng', {'HONG': '1'})
    rc, out = _chay(may, '--ngay')
    assert rc == 1
    assert 'pg_restore' not in _docker_log(may)
    assert 'TỰ QUAY LẠI' in out


def test_file_sua_tay_thi_khong_cap_nhat(may):
    _commit(may, 'Mới', {'a.txt': '1'})
    with open(may['clone'] / 'scripts' / '_compose.sh', 'a') as f:
        f.write('# sửa tay\n')
    rc, out = _chay(may, '--ngay')
    assert rc == 1 and 'sửa tay' in out
    assert _docker_log(may) == ''


@pytest.mark.parametrize(('khoa', 'mang', 'daemon', 'co_one', 'luu_y'), [
    ('one_app_test', 0, 0, True, False), ('one_app_test', 1, 0, False, True), ('one_app_test', 1, 1, True, False), ('', 0, 0, False, False)])
def test_go_han_one_app_van_len(tmp_path, khoa, mang, daemon, co_one, luu_y):
    """Mạng của ONE không còn thì bỏ docker-compose.one.yml; không hỏi được docker thì giữ như cũ."""
    (tmp_path / 'scripts').mkdir()
    (tmp_path / 'deploy').mkdir()
    (tmp_path / 'bin').mkdir()
    shutil.copy(ROOT / 'scripts' / '_compose.sh', tmp_path / 'scripts')
    (tmp_path / 'deploy' / '.env').write_text(f'TD_ONE_OUTBOX_KEY={khoa}\n')
    docker = tmp_path / 'bin' / 'docker'
    docker.write_text(f'#!/usr/bin/env bash\ncase "$1" in network) exit {mang} ;; info) exit {daemon} ;; esac\n')
    docker.chmod(0o755)
    r = subprocess.run(['bash', '-euo', 'pipefail', '-c', '. scripts/_compose.sh; echo "${DC[@]}"'], cwd=tmp_path, capture_output=True, text=True,
                       env={**os.environ, 'PATH': f"{tmp_path / 'bin'}:{os.environ['PATH']}"})
    assert r.returncode == 0, r.stderr
    assert ('docker-compose.one.yml' in r.stdout) is co_one and r.stdout.strip().endswith('--env-file deploy/.env')
    assert ('LƯU Ý' in r.stderr) is luu_y


def test_khong_con_lenh_bat_app_thieu_mang_one():
    """28/12/2026: lệnh ghép tay thiếu docker-compose.one.yml làm api rơi khỏi mạng của ONE, app im lặng 19 giờ."""
    sai = []
    for thu_muc, duoi in (('docs', '*.md'), ('deploy', '*.yml'), ('scripts', '*.sh'), ('scripts', '*.py')):
        for f in sorted((ROOT / thu_muc).rglob(duoi)):
            for so, dong in enumerate(f.read_text(encoding='utf-8').splitlines(), 1):
                if 'docker-compose.tunnel.yml' in dong and ' up -d' in dong and 'docker-compose.one.yml' not in dong:
                    sai.append(f'{f.relative_to(ROOT)}:{so}')
    assert not sai, 'Dùng scripts/tu-cap-nhat.sh --ngay hoặc scripts/_compose.sh: ' + ', '.join(sai)
