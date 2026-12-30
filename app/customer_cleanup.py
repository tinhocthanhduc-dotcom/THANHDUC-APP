"""B7 Dọn khách (TUẤN duyệt mẫu 09/12/2026): gợi ý khách trùng, gộp khách, khách đang giao dịch thiếu thông tin.

Anh chốt 09/12/2026:
- Gộp thì chuyển HẾT lịch sử (đơn, phiếu, thiết bị, công nợ, Zalo...) sang mã giữ; mã bị gộp thành DA_GOP + merged_into.
- Chỉ giám đốc bấm Gộp (không hoàn tác được). Kinh doanh/kế toán xem và xếp "Không phải trùng".
- Thiếu MST/SĐT/địa chỉ chỉ nhắc, không chặn bán.
Không đụng tiền hay tồn kho: công nợ chỉ đổi mã khách, tổng nợ không đổi.
"""
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, selectinload

from . import audit
from . import customers as customer_svc
from .errors import BusinessError
from .models import (Customer, CustomerContact, CustomerNotDuplicate, CustomerOpeningDebt, CustomerPhone, SalesOrder,
                     ServiceTicket, User)
from .security import has_role
from .service_tickets import CLOSED

VIEWERS = ('sales', 'finance')  # cộng thêm giám đốc (has_role tự cho phép)
ACTIVE_DAYS = 90
# Bảng có cột trỏ tới customers.code mà gộp phải xử lý riêng, không đổi mã hàng loạt.
SPECIAL = {('customers', 'merged_into'), ('customer_phones', 'customer_code'), ('customer_contacts', 'customer_code'),
           ('customer_opening_debts', 'customer_code'), ('customer_not_duplicates', 'code_a'), ('customer_not_duplicates', 'code_b')}
_SAFE = re.compile(r'^[a-z_][a-z0-9_]*$')


def can_view(user: User) -> bool:
    return has_role(user, *VIEWERS)


def can_merge(user: User) -> bool:
    return 'director' in (user.roles or [])


def _norm_name(name: str) -> str:
    return re.sub(r'\s+', '', (name or '').lower())


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def _activity(session: Session, codes=None) -> dict:
    """Số đơn bán (không hủy), số phiếu dịch vụ (không hủy), lần giao dịch cuối của từng khách."""
    out = defaultdict(lambda: dict(orders=0, tickets=0, last=None))
    for model, key in ((SalesOrder, 'orders'), (ServiceTicket, 'tickets')):
        stmt = select(model.customer_code, func.count(), func.max(model.created_at)).where(model.status != 'DA_HUY')
        if codes is not None:
            stmt = stmt.where(model.customer_code.in_(codes))
        for code, n, last in session.execute(stmt.group_by(model.customer_code)):
            row = out[code]
            row[key] = n
            if last and (row['last'] is None or last > row['last']):
                row['last'] = last
    return out


def _active_customers(session: Session) -> list[Customer]:
    return list(session.scalars(select(Customer).options(selectinload(Customer.phones))
                                .where(Customer.status == 'DANG_DUNG', Customer.is_test.is_(False), Customer.is_walk_in.is_(False)).order_by(Customer.code)))


def duplicate_groups(session: Session) -> list[dict]:
    """Nhóm khách có thể trùng: cùng tên (bỏ khoảng trắng, hoa thường) hoặc cùng SĐT hoặc cùng MST.

    Cặp đã xếp "Không phải trùng" không nối nhóm. Nhóm có giao dịch lên trước; mã giữ gợi ý = nhiều đơn/phiếu nhất, có MST.
    """
    people = _active_customers(session)
    by_code = {c.code: c for c in people}
    keys = defaultdict(set)
    for c in people:
        name = _norm_name(c.name)
        if len(name) >= 3:
            keys[('Tên', name)].add(c.code)
        for p in c.phones:
            keys[('SĐT', p.phone)].add(c.code)
        if c.tax_code:
            keys[('MST', c.tax_code)].add(c.code)
    dismissed = set(session.execute(select(CustomerNotDuplicate.code_a, CustomerNotDuplicate.code_b)).tuples())
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    reasons = defaultdict(set)
    for (label, _), codes in keys.items():
        if len(codes) < 2:
            continue
        codes = sorted(codes)
        for i, a in enumerate(codes):
            for b in codes[i + 1:]:
                if (a, b) in dismissed:
                    continue
                parent[find(a)] = find(b)
                reasons[_pair(a, b)].add(label)
    members = defaultdict(list)
    for code in parent:
        members[find(code)].append(code)
    groups = [sorted(g) for g in members.values() if len(g) > 1]
    act = _activity(session, [c for g in groups for c in g]) if groups else {}
    out = []
    for codes in groups:
        rows = []
        for code in codes:
            c, a = by_code[code], act.get(code) or dict(orders=0, tickets=0, last=None)
            rows.append(dict(code=code, name=c.name, kind=c.kind, tax_code=c.tax_code, address=c.address,
                             phones=[p.phone for p in c.phones if not p.is_contact] or [p.phone for p in c.phones],
                             orders=a['orders'], tickets=a['tickets'], last=a['last'], version=c.version))
        keep = max(rows, key=lambda r: (r['orders'] + r['tickets'], bool(r['tax_code']), bool(r['phones']), r['code'] == min(codes)))
        why = set()
        for i, a in enumerate(codes):
            for b in codes[i + 1:]:
                why |= reasons.get((a, b), set())
        out.append(dict(rows=rows, keep=keep['code'], why=[w for w in ('Tên', 'SĐT', 'MST') if w in why],
                        busy=sum(r['orders'] + r['tickets'] for r in rows), active=sum(1 for r in rows if r['orders'] + r['tickets'])))
    out.sort(key=lambda g: (-(g['active'] > 0), -g['busy'], g['rows'][0]['name'].lower()))
    return out


def missing_info(session: Session, today=None) -> list[dict]:
    """Khách đang dùng có đơn bán/phiếu dịch vụ trong ACTIVE_DAYS ngày mà thiếu MST (công ty), SĐT hoặc địa chỉ."""
    since = datetime.now(timezone.utc) - timedelta(days=ACTIVE_DAYS)
    people = {c.code: c for c in _active_customers(session)}
    act = _activity(session)
    rows = []
    for code, a in act.items():
        c = people.get(code)
        if c is None or a['last'] is None or a['last'] < since:
            continue
        lack = []
        if c.kind == 'CONG_TY' and not c.tax_code:
            lack.append('MST')
        if not c.phones:
            lack.append('SĐT')
        if not (c.address or '').strip():
            lack.append('Địa chỉ')
        if lack:
            rows.append(dict(code=code, name=c.name, kind=c.kind, lack=lack, orders=a['orders'], tickets=a['tickets'],
                             last=a['last'], version=c.version))
    rows.sort(key=lambda r: (-(r['orders'] + r['tickets']), r['name'].lower()))
    return rows


def active_count(session: Session) -> int:
    since = datetime.now(timezone.utc) - timedelta(days=ACTIVE_DAYS)
    codes = set()
    for model in (SalesOrder, ServiceTicket):
        codes |= set(session.scalars(select(model.customer_code).where(model.status != 'DA_HUY', model.created_at >= since)))
    if not codes:
        return 0
    return session.scalar(select(func.count()).where(Customer.code.in_(codes), Customer.status == 'DANG_DUNG',
                                                     Customer.is_test.is_(False))) or 0


def merged_since(session: Session, days: int = 7) -> int:
    from .models import AuditLog
    since = datetime.now(timezone.utc) - timedelta(days=days)
    return session.scalar(select(func.count()).where(AuditLog.action == 'customer.merge', AuditLog.at >= since)) or 0


def dismiss(session: Session, user: User, codes: list[str]) -> int:
    """Xếp cả nhóm "Không phải trùng": ghi mọi cặp trong nhóm."""
    if not can_view(user):
        raise BusinessError('FORBIDDEN', 'Tài khoản không có quyền dọn khách.', status=403)
    codes = sorted({c for c in codes if c})
    if len(codes) < 2:
        raise BusinessError('BAD_GROUP', 'Nhóm cần ít nhất 2 khách.')
    found = set(session.scalars(select(Customer.code).where(Customer.code.in_(codes))))
    if found != set(codes):
        raise BusinessError('NOT_FOUND', 'Không tìm thấy khách trong nhóm.', status=404)
    have = set(session.execute(select(CustomerNotDuplicate.code_a, CustomerNotDuplicate.code_b)
                               .where(CustomerNotDuplicate.code_a.in_(codes), CustomerNotDuplicate.code_b.in_(codes))).tuples())
    n = 0
    for i, a in enumerate(codes):
        for b in codes[i + 1:]:
            if (a, b) not in have:
                session.add(CustomerNotDuplicate(code_a=a, code_b=b, created_by=user.id))
                n += 1
    audit.record(session, user, 'customer.not_duplicate', 'customer', ','.join(codes)[:64], None, {'codes': codes})
    session.commit()
    return n


def _references(session: Session) -> list[tuple[str, str, bool]]:
    """Mọi cột khóa ngoại trỏ tới customers.code (đọc từ database, bảng mới thêm sau này cũng được chuyển)."""
    rows = session.execute(text("""
        select c.conrelid::regclass::text as tbl, a.attname as col,
               exists (select 1 from information_schema.columns i
                       where i.table_schema = current_schema() and i.table_name = c.conrelid::regclass::text and i.column_name = 'version') as has_version
        from pg_constraint c
        join pg_attribute a on a.attrelid = c.conrelid and a.attnum = any(c.conkey)
        where c.contype = 'f' and c.confrelid = 'customers'::regclass
        order by 1, 2""")).all()
    out = []
    for tbl, col, has_version in rows:
        tbl = tbl.split('.')[-1].strip('"')
        if (tbl, col) in SPECIAL:
            continue
        if not (_SAFE.match(tbl) and _SAFE.match(col)):
            raise BusinessError('MERGE_SCHEMA', 'Không gộp được: tên bảng lạ trong database.', status=500)
        out.append((tbl, col, bool(has_version)))
    return out


def preview(session: Session, source_code: str, target_code: str) -> dict:
    """Những gì sẽ chuyển khi gộp source vào target, và lý do chặn nếu có. Chỉ đọc."""
    source = customer_svc.load(session, source_code, resolve_merged=False)
    target = customer_svc.load(session, target_code, resolve_merged=False)
    blocks = []
    if source.code == target.code:
        blocks.append('Hai mã giống nhau.')
    if source.status == 'DA_GOP' or target.status == 'DA_GOP':
        blocks.append('Có mã đã gộp trước đó.')
    if target.status != 'DANG_DUNG':
        blocks.append('Mã giữ đang ngừng giao dịch, mở lại trước khi gộp.')
    if source.is_test != target.is_test:
        blocks.append('Không gộp khách thử với khách thật.')
    if source.tax_code and target.tax_code and source.tax_code != target.tax_code:
        blocks.append(f'Hai mã có MST khác nhau ({source.tax_code} và {target.tax_code}): hai pháp nhân, không gộp.')
    debts = session.scalar(select(func.count()).where(CustomerOpeningDebt.customer_code.in_([source.code, target.code]))) or 0
    if debts > 1:
        blocks.append('Cả hai mã đều có nợ đầu kỳ: kế toán gộp nợ đầu kỳ về một mã trước.')
    open_tickets = list(session.scalars(select(ServiceTicket.number).where(ServiceTicket.customer_code == source.code,
                                                                          ServiceTicket.status.not_in(CLOSED)).order_by(ServiceTicket.id)))
    if open_tickets:
        blocks.append('Mã bị gộp còn phiếu dịch vụ đang làm: ' + ', '.join(open_tickets[:5]) + '. Xong phiếu rồi gộp.')
    counts = {}
    for tbl, col, _ in _references(session):
        n = session.execute(text(f'select count(*) from {tbl} where {col} = :c'), {'c': source.code}).scalar() or 0
        if n:
            counts[tbl] = counts.get(tbl, 0) + n
    has_debt = session.scalar(select(func.count()).where(CustomerOpeningDebt.customer_code == source.code)) or 0
    if has_debt:
        counts['customer_opening_debts'] = has_debt
    return dict(source=source, target=target, blocks=blocks, counts=counts)


LABELS = {'sales_orders': 'Đơn bán', 'service_tickets': 'Phiếu dịch vụ', 'quotes': 'Báo giá', 'equipment': 'Thiết bị',
          'customer_sites': 'Địa điểm', 'cash_docs': 'Phiếu thu chi', 'stock_docs': 'Phiếu kho', 'zalo_chats': 'Hộp Zalo',
          'customer_ink_calls': 'Lịch gọi mực', 'customer_messages': 'Tin gửi khách', 'customer_opening_debts': 'Nợ đầu kỳ',
          'web_requests': 'Khách web', 'quick_quotes': 'Báo giá nhanh', 'repair_quote_groups': 'Báo giá gộp', 'contract_quotes': 'Báo giá hợp đồng',
          'zalo_ticket_drafts': 'Phiếu nháp Zalo', 'zalo_triage': 'Tin Zalo đã phân loại', 'zalo_agent_logs': 'Nhật ký trợ lý Zalo'}


def merge(session: Session, user: User, source_code: str, target_code: str, source_version: int, target_version: int) -> Customer:
    """Gộp source vào target: chuyển mọi chứng từ/liên kết sang target, source thành DA_GOP. Chỉ giám đốc."""
    if not can_merge(user):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được gộp khách.', status=403)
    info = preview(session, source_code, target_code)
    source, target = info['source'], info['target']
    if source.is_walk_in or target.is_walk_in:
        raise BusinessError('WALK_IN_LOCKED', 'Khách lẻ là bản ghi chung của hệ thống, không gộp được.', status=409)
    if source.version != source_version or target.version != target_version:
        raise BusinessError('VERSION_CONFLICT', 'Khách vừa được sửa, hãy tải lại trang rồi gộp.', status=409)
    if info['blocks']:
        raise BusinessError('MERGE_BLOCKED', info['blocks'][0], {'blocks': info['blocks']}, status=409)
    # Khóa 2 dòng khách theo thứ tự mã để hai người gộp cùng lúc không chéo nhau.
    session.execute(select(Customer.code).where(Customer.code.in_([source.code, target.code])).order_by(Customer.code).with_for_update())
    before = dict(source=customer_svc.snapshot(source), target=customer_svc.snapshot(target))
    moved = {}
    for tbl, col, has_version in _references(session):
        bump = ', version = version + 1' if has_version else ''
        n = session.execute(text(f'update {tbl} set {col} = :t{bump} where {col} = :s'), {'t': target.code, 's': source.code}).rowcount
        if n:
            moved[tbl] = moved.get(tbl, 0) + n
    # Khách đã gộp vào source trước đây: trỏ thẳng về target.
    for c in session.scalars(select(Customer).where(Customer.merged_into == source.code)):
        c.merged_into = target.code
    debt = session.scalar(select(CustomerOpeningDebt).where(CustomerOpeningDebt.customer_code == source.code))
    if debt is not None:
        debt.customer_code = target.code
        moved['customer_opening_debts'] = 1
    # Gợi ý "không trùng" của source không còn ý nghĩa.
    session.query(CustomerNotDuplicate).filter((CustomerNotDuplicate.code_a == source.code) | (CustomerNotDuplicate.code_b == source.code)).delete(synchronize_session=False)
    have = {p.phone for p in target.phones}
    new_phones = [CustomerPhone(phone=p.phone, is_contact=p.is_contact) for p in source.phones if p.phone not in have]
    contacts = [CustomerContact(name=x.name, phones=list(x.phones), note=x.note) for x in source.contacts]
    tax = source.tax_code
    source.phones = []
    source.contacts = []
    source.status = 'DA_GOP'
    source.merged_into = target.code
    session.flush()  # bỏ MST của source khỏi chỉ mục duy nhất trước khi đưa sang target
    target.phones.extend(new_phones)
    target.contacts.extend(contacts)
    if not target.tax_code and tax:
        target.tax_code = tax
    for field in ('address', 'email'):
        if not (getattr(target, field) or '').strip() and (getattr(source, field) or '').strip():
            setattr(target, field, getattr(source, field))
    if source.note.strip():
        target.note = (target.note + '\n' if target.note.strip() else '') + f'[Gộp từ {source.code}] {source.note.strip()}'[:2000]
    olds = list(target.old_codes or [])
    for code in [source.code, *(source.old_codes or [])]:
        if code not in olds:
            olds.append(code)
    target.old_codes = olds
    target.search_text = customer_svc._search_text(target)
    session.flush()
    audit.record(session, user, 'customer.merge', 'customer', target.code, before,
                 dict(target=customer_svc.snapshot(target), merged=source.code, moved=moved))
    session.commit()
    return target


def weekly_line(session: Session) -> str:
    """Một dòng cho tin Zalo thứ Bảy của giám đốc."""
    lack = len(missing_info(session))
    groups = duplicate_groups(session)
    busy = sum(1 for g in groups if g['active'])
    return f'Dọn khách: còn {lack} khách đang giao dịch thiếu thông tin, {len(groups)} nhóm có thể trùng ({busy} nhóm có giao dịch)'
