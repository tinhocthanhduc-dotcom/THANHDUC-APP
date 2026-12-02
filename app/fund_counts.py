"""Kiểm quỹ (TUẤN duyệt mẫu 02/12/2026).

Kế toán hoặc giám đốc nhập số thực tế (tiền đếm được / số trên sao kê). App so với số dư sổ lúc đó:
- Khớp: chỉ lưu lần kiểm.
- Lệch: bắt buộc lý do; chờ giám đốc duyệt (kế toán không tự ghi sổ, TUẤN chọn 02/12). Giám đốc tự kiểm thì ghi luôn.
Khi ghi: lập phiếu thu (thừa) / phiếu chi (thiếu) đúng phần chênh, ngày hôm nay, danh mục Chênh lệch kiểm quỹ,
qua cash_docs.insert + cash_posting.post_in_tx (không ghi số dư trực tiếp). Phần chênh tính lúc kiểm vẫn đúng dù sau đó
có phiếu khác, vì phiếu đó làm thay đổi cả sổ lẫn tiền thật như nhau.
"""
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import audit, cash_docs as docs, cash_posting, day_closings
from .errors import BusinessError
from .finance_catalogs import check_reader, check_writer, check_version
from .models import CashCategory, Fund, FundBalance, FundCount
from .schemas import CashDocIn
from .security import has_role
from .text import fold

STATES = {'KHOP': 'Khớp', 'CHO_DUYET': 'Chờ duyệt', 'DA_GHI': 'Đã ghi', 'TU_CHOI': 'Từ chối'}
# Chiều thu/chi → (mã, tên) danh mục chênh lệch; migration 0116 tạo sẵn, thiếu thì tạo lại khi ghi.
CATS = {'THU': ('CL-KIEM-QUY-THUA', 'Chênh lệch kiểm quỹ (thừa)'), 'CHI': ('CL-KIEM-QUY-THIEU', 'Chênh lệch kiểm quỹ (thiếu)')}
SOURCE = 'FUND_COUNT'
MAX_AMOUNT = 1_000_000_000_000


def snapshot(row):
    return {c.name: v.isoformat() if isinstance(v := getattr(row, c.name), (date, datetime)) else v
            for c in FundCount.__table__.columns}


def _record(session, user, row, action, before, reason=''):
    session.flush()
    audit.record(session, user, 'fund_count.' + action, 'fund_count', str(row.id), before, snapshot(row), reason)


def _director(user):
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được ghi sổ hoặc từ chối chênh lệch kiểm quỹ.', status=403)


def parse_amount(raw) -> int:
    text = str(raw or '').replace('.', '').replace(',', '').replace(' ', '').strip()
    if not text.isdigit() or int(text) > MAX_AMOUNT:
        raise BusinessError('BAD_AMOUNT', 'Nhập số thực tế là số nguyên đồng, từ 0 trở lên.')
    return int(text)


def _vnd(n):
    return f'{n:,}'.replace(',', '.')


def _category(session, user, direction):
    code, name = CATS[direction]
    row = session.scalar(select(CashCategory).where(CashCategory.code == code).with_for_update()
                         .execution_options(populate_existing=True))
    if row is None:
        row = CashCategory(code=code, name=name, direction=direction, note='Tạo bởi Kiểm quỹ', pl_kind='CHI_PHI',
                           pl_group='Chênh lệch quỹ', active=True, search_text=fold(f'{code} {name}'))
        session.add(row)
        session.flush()
        audit.record(session, user, 'cash_category.create', 'cash_category', code, None,
                     {'code': code, 'name': name, 'direction': direction})
    elif not row.active or row.direction != direction:
        raise BusinessError('BAD_CATEGORY', f'Danh mục {name} đang ngừng dùng hoặc sai chiều thu chi. Bật lại ở Danh mục thu chi.')
    return code


def _post(session, user, row):
    """Trong transaction nơi gọi: lập và ghi sổ phiếu chênh lệch, gắn vào lần kiểm."""
    day_closings.check_open(session, docs.today())
    direction = 'THU' if row.diff > 0 else 'CHI'
    note = row.note.strip()
    body = CashDocIn(kind='PT' if row.diff > 0 else 'PC', doc_date=docs.today(), fund_code=row.fund_code,
                     category_code=_category(session, user, direction), amount=abs(row.diff),
                     description=(f'Kiểm quỹ {row.fund_code} ngày {row.count_date:%d/%m/%Y}: sổ {_vnd(row.book_amount)}, '
                                  f'thực tế {_vnd(row.real_amount)}. {note}')[:2000],
                     source_type=SOURCE, source_id=str(row.id))
    doc = docs.insert(session, user, body)
    cash_posting.post_in_tx(session, user, doc.id, doc.version)
    row.status, row.doc_id, row.decided_by, row.decided_at = 'DA_GHI', doc.id, user.id, datetime.now(UTC)
    return doc


def create(session, user, fund_code, real_amount, note=''):
    check_writer(user)
    note = str(note or '').strip()
    if len(note) > 1000:
        raise BusinessError('NOTE_TOO_LONG', 'Lý do tối đa 1000 ký tự.')
    real = parse_amount(real_amount)
    try:
        with docs._transaction(session):
            fund = session.scalar(select(Fund).where(Fund.code == fund_code).with_for_update(read=True)
                                  .execution_options(populate_existing=True))
            if fund is None or not fund.active:
                raise BusinessError('BAD_FUND', 'Quỹ không tồn tại hoặc đã ngừng sử dụng.')
            # Khóa số dư để số sổ không đổi giữa lúc đọc và lúc lưu lần kiểm.
            book = cash_posting._lock_balances(session, {fund.code})[fund.code].balance
            diff = real - book
            if diff and not note:
                raise BusinessError('REASON_REQUIRED', 'Số thực tế lệch với sổ: hãy ghi lý do hoặc ghi chú.')
            if session.scalar(select(FundCount.id).where(FundCount.fund_code == fund.code, FundCount.status == 'CHO_DUYET')):
                raise BusinessError('COUNT_PENDING', 'Quỹ này đang có lần kiểm chờ giám đốc duyệt. Duyệt hoặc từ chối lần đó trước.', status=409)
            row = FundCount(fund_code=fund.code, count_date=docs.today(), book_amount=book, real_amount=real, diff=diff,
                            note=note, status='KHOP' if diff == 0 else 'CHO_DUYET', counted_by=user.id,
                            counted_at=datetime.now(UTC), decide_reason='')
            session.add(row)
            _record(session, user, row, 'create', None, note)
            if diff and has_role(user, 'director'):
                before = snapshot(row)
                _post(session, user, row)
                _record(session, user, row, 'approve', before, note)
    except IntegrityError as exc:
        if getattr(getattr(exc.orig, 'diag', None), 'constraint_name', '') == 'uq_fund_counts_pending':
            raise BusinessError('COUNT_PENDING', 'Quỹ này đang có lần kiểm chờ giám đốc duyệt.', status=409) from exc
        raise
    return row


def _load(session, ident):
    row = session.scalar(select(FundCount).where(FundCount.id == ident).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy lần kiểm quỹ.', status=404)
    return row


def _pending(row, version):
    check_version(row, version)
    if row.status != 'CHO_DUYET':
        raise BusinessError('BAD_STATUS', 'Lần kiểm này đã được xử lý.', status=409)


def approve(session, user, ident, version):
    _director(user)
    with docs._transaction(session):
        row = _load(session, ident)
        _pending(row, version)
        before = snapshot(row)
        _post(session, user, row)
        _record(session, user, row, 'approve', before)
    return row


def reject(session, user, ident, reason, version):
    _director(user)
    with docs._transaction(session):
        row = _load(session, ident)
        _pending(row, version)
        reason = (reason or '').strip()
        if not reason or len(reason) > 2000:
            raise BusinessError('REASON_REQUIRED', 'Từ chối phải nhập lý do (tối đa 2000 ký tự).')
        before = snapshot(row)
        row.status, row.decide_reason, row.decided_by, row.decided_at = 'TU_CHOI', reason, user.id, datetime.now(UTC)
        _record(session, user, row, 'reject', before, reason)
    return row


def history(session, user, fund_code, limit=20):
    check_reader(user)
    return list(session.scalars(select(FundCount).where(FundCount.fund_code == fund_code)
                                .order_by(FundCount.id.desc()).limit(limit)))


def pending(session):
    return list(session.scalars(select(FundCount).where(FundCount.status == 'CHO_DUYET').order_by(FundCount.id)))


def book_balance(session, user, fund_code):
    check_reader(user)
    return session.scalar(select(FundBalance.balance).where(FundBalance.fund_code == fund_code)) or 0
