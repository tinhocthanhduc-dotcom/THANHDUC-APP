"""B1 đo việc dùng thật (TUẤN duyệt mẫu 09/12/2026). CHỈ ĐỌC.

Ba câu hỏi, lấy từ hai nguồn có sẵn, không thêm bảng:
1. Ai dùng màn nào: nhật ký mở màn của app/perf.py (lượt GET có mã người dùng u). Tài khoản phụ gộp về người chính.
2. Màn nào không ai mở 30 ngày: mục menu (app/web/nav.py) không khớp lượt mở nào.
3. Việc anh còn làm thay: audit_log, tài khoản giám đốc + tài khoản phụ của giám đốc so với nhân viên.
Không đọc nội dung phiếu; chỉ đếm.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select, text

from . import perf
from .models import User

DAYS = {'7-ngay': ('7 ngày', 7), '30-ngay': ('30 ngày', 30)}
IDLE_DAYS = 30
TOP = 4
SHARE_WARN = 20   # tô vàng khi anh làm trên 20%
# Việc ghi sổ hay làm thay: nhãn → action trong audit_log.
TASKS = (('Lập báo thu', 'sales_receipt.report'), ('Xác nhận báo thu', 'sales_receipt.confirm'),
         ('Lập phiếu thu chi', 'cash_doc.create'), ('Phiếu kho', 'stock_doc.create'),
         ('Nhận đơn dịch vụ', 'service_ticket.create'), ('Lập đơn bán', 'sales_order.create'),
         ('Lập báo giá', 'quote.create'))
SKIP_PREFIX = ('/static', '/attachments', '/ca-nhan/toc-do', '/health', '/api', '/dot/', '/marketing/')


def _screen(route):
    from .web import nav
    item = nav.matching(route.split('{')[0].rstrip('/') or '/')
    return item['label'] if item else route


def _opens(rows):
    """Lượt mở màn thật: GET thành công, bỏ hỏi nền 15 giây, tệp tĩnh, ảnh, API."""
    for r in rows:
        route = r.get('r', '')
        if r.get('k') != 's' or r.get('m') != 'GET' or not (200 <= int(r.get('st') or 0) < 400):
            continue
        if route in perf.POLLING or route.startswith(SKIP_PREFIX) or not route.startswith('/'):
            continue
        yield r


def _people(session):
    """id → (id người chính, tên); bỏ tài khoản hệ thống và AI."""
    from .nhan_vien_ao import SYSTEM_USERNAME
    users = list(session.scalars(select(User)))
    main = {}
    for u in users:
        if u.username == SYSTEM_USERNAME or 'ai_agent' in (u.roles or []):
            continue
        main[u.id] = u.main_user_id or u.id
    names = {u.id: u.full_name or u.username for u in users}
    return main, names, {u.id: u for u in users}


def data_days(today=None):
    """Số ngày đã có tệp số đo (tối đa KEEP_DAYS), để báo khi chưa đủ 30 ngày."""
    today = today or datetime.now(perf.VN).date()
    return sum(1 for i in range(perf.KEEP_DAYS) if perf._file(today - timedelta(days=i)).exists())


def who_uses(session, days, today=None):
    main, names, users = _people(session)
    per = defaultdict(Counter)
    subs = defaultdict(set)
    for r in _opens(perf.read(days, today)):
        uid = r.get('u')
        if not isinstance(uid, int) or uid not in main:
            continue
        owner = main[uid]
        if owner != uid:
            subs[owner].add(names.get(uid, f'#{uid}'))
        per[owner][_screen(r['r'])] += 1
    out = []
    for owner, c in per.items():
        screens = c.most_common()
        out.append(dict(id=owner, name=names.get(owner, f'#{owner}'), n=sum(c.values()), kinds=len(c),
                        subs=sorted(subs.get(owner, ())), top=screens[:TOP], rest=screens[TOP:]))
    out.sort(key=lambda p: -p['n'])
    return out


def idle_screens(today=None):
    """Mục menu không ai mở trong 30 ngày (không tính mục ẩn và trang của thợ đi từ màn thợ)."""
    from .web import nav
    seen = {r['r'] for r in _opens(perf.read(IDLE_DAYS, today))}
    used = set()
    for route in seen:
        item = nav.matching(route.split('{')[0].rstrip('/') or '/')
        if item:
            used.add(id(item))
    out = []
    for group in nav.GROUPS + nav.ACCOUNT_GROUPS:
        for item in group['items']:
            if item.get('hidden') or id(item) in used:
                continue
            out.append(dict(label=item['label'], group=group['label'] or 'Đầu menu', href=item['href']))
    return out


def done_for_staff(session, days=IDLE_DAYS, now=None):
    """Việc ghi sổ: số lần giám đốc (gồm tài khoản phụ) làm so với nhân viên."""
    main, names, users = _people(session)
    boss = {uid for uid, m in main.items() if 'director' in (users[m].roles or [])}
    now = now or datetime.now(perf.VN)
    since = now - timedelta(days=days)
    actions = [a for _, a in TASKS]
    rows = session.execute(text('select user_id, action, count(*) n from audit_log where at >= :s and action = any(:a) and user_id is not null group by 1, 2'),
                           dict(s=since, a=actions)).all()
    me, staff = Counter(), Counter()
    for r in rows:
        if r.user_id in boss:
            me[r.action] += r.n
        elif r.user_id in main:
            staff[r.action] += r.n
    out = []
    for label, action in TASKS:
        a, b = me[action], staff[action]
        if a + b == 0:
            continue
        share = round(100 * a / (a + b))
        out.append(dict(label=label, me=a, staff=b, share=share, warn=share > SHARE_WARN))
    return out


def page(session, ky, today=None, now=None):
    ky = ky if ky in DAYS else '7-ngay'
    return dict(people=who_uses(session, DAYS[ky][1], today), idle=idle_screens(today), tasks=done_for_staff(session, now=now),
                have=data_days(today), ky=ky)


def weekly_text(session, base, today=None, now=None):
    """Tin Zalo tóm tắt tuần cho giám đốc (thứ Bảy, gộp vào tin 17:45)."""
    from .nhan_su_ai import short_names
    today = today or datetime.now(perf.VN).date()
    people = who_uses(session, 7, today)
    if not people:
        return None
    main, names, users = _people(session)
    staff = [p for p in people if 'director' not in (users[p['id']].roles or [])]
    short = short_names([users[p['id']] for p in staff])
    start = today - timedelta(days=6)
    lines = [f'📊 DÙNG APP TUẦN {start:%d/%m}–{today:%d/%m}']
    if staff:
        lines.append(' · '.join(f"{short[p['id']]} {p['n']} lượt" if i == 0 else f"{short[p['id']]} {p['n']}" for i, p in enumerate(staff)))
    total = Counter()
    for p in people:
        for label, n in p['top'] + p['rest']:
            total[label] += n
    if total:
        lines.append('Màn dùng nhiều: ' + ', '.join(label for label, _ in total.most_common(3)))
    tasks = done_for_staff(session, days=7, now=now)
    mine = [t for t in tasks if t['me']]
    if mine:
        lines.append('Anh làm thay: ' + ', '.join(f"{t['me']} {t['label'].lower()} ({t['share']}%)" for t in mine[:3]))
    else:
        lines.append('Anh làm thay: không có')
    idle = idle_screens(today)
    have = data_days(today)
    lines.append(f'Màn không ai mở 30 ngày: {len(idle)}' + (f' (mới có {have} ngày số liệu)' if have < IDLE_DAYS else ''))
    # B7 (TUẤN duyệt mẫu 09/12/2026): tiến độ dọn khách trong tin tuần.
    from . import customer_cleanup
    lines.append(customer_cleanup.weekly_line(session) + f' · {base}/khach-hang/don-dep')
    lines.append(f'Xem: {base}/toc-do?tab=dung')
    return '\n'.join(lines)
