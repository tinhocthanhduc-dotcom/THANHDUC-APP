"""Cổng /one/v1 phần thêm (TUẤN 11/12/2026, tài liệu ONE mục "Bổ sung" và "Tài chính"). Cùng router, khóa, giới hạn,
nhật ký với app/one_api.py.

- Bổ sung (one_read): staff, kpi-targets, equipment, contracts, ink-calls, quick-quotes.
- Tài chính (one_finance): suppliers, purchase-orders, supplier-payments, payables, funds, cash-categories, cash-docs,
  service-expenses, stock-movements, pl-monthly, day-closings, payroll-monthly, commissions.
Không trả: lương từng người, hồ sơ nhân viên, SĐT/email nhân viên, số tài khoản/ngân hàng/chủ tài khoản quỹ, ghi chú, lý do.
Công nợ NCC gọi supplier_debts._balances() (màn Công nợ NCC); lãi lỗ gọi profit_report.summary_data() (màn Lãi lỗ).
"""
from __future__ import annotations

from datetime import date, datetime

from fastapi import Depends
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .db import get_session
from .errors import BusinessError
from .models import (AiKey, CashCategory, CashDoc, CommissionLine, CommissionMonth, ContractQuote, Customer, CustomerInkCall,
                     DayClosing, Equipment, Fund, FundBalance, KpiTarget, PayrollLine, PayrollMonth, Product, PurchaseOrder,
                     PurchaseOrderLine, PurchaseReceipt, PurchaseReceiptLine, PurchaseReturn, PurchaseReturnLine, QuickQuote,
                     ServiceExpense, StockDoc, StockLedger, Supplier, SupplierPayment, User)
from .one_api import (TZ, _day, _inc_cursor, _incremental, _iso, _key_dep, _limit, _out, _qty, _serve, _sid, _since,
                      decode_cursor, encode_cursor, read_key, router)

FINANCE = 'one_finance'
finance_key = _key_dep(FINANCE)

CONTRACT_STATUS = {'CHO': 'sent', 'DA_KY': 'active', 'NGUNG': 'stopped', 'HET_HAN': 'expired', 'HET_AP': 'ended'}
QUICK_STATUS = {'MOI': 'draft', 'DA_GUI': 'sent', 'CHUYEN_PHIEU': 'accepted', 'KHONG_SUA': 'rejected'}


def _not_test_customer(col):
    return or_(col.is_(None), ~col.in_(select(Customer.code).where(Customer.is_test.is_(True))))


def _params(updated_since, cursor, lim, **extra):
    return dict(updated_since=updated_since, cursor=bool(cursor), limit=lim, **extra)


def _int_key(v):
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError('id')
    return v


def _date_key(v):
    return date.fromisoformat(v)


def _list(path, key_dep, stmt_fn, ts, key, row_fn, batch=None, key_parse=None):
    """Đăng ký một đường đọc tăng dần: stmt_fn() trả câu select có cột nhãn sort_ts, sort_key."""
    def handler(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
                k: AiKey = Depends(key_dep), session: Session = Depends(get_session)):
        since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

        def build():
            rows, nxt = _incremental(session, stmt_fn(), ts(), key(), since, cur, lim, key_parse)
            extra = batch(session, rows) if batch else None
            return _out([row_fn(r, extra) for r in rows], nxt)
        return _serve(session, k, path, _params(updated_since, cursor, lim), build)
    handler.__name__ = 'one_' + path.strip('/').replace('-', '_')
    router.add_api_route(path, handler, methods=['GET'], name=handler.__name__)


# ======================= Bổ sung (one_read) =======================

def _staff_ts():
    return func.coalesce(User.updated_at, User.created_at)


_list('/staff', read_key,
      lambda: select(User.id, User.full_name, User.roles, User.active, User.main_user_id, _staff_ts().label('sort_ts'), User.id.label('sort_key')),
      _staff_ts, lambda: User.id,
      lambda r, _: dict(external_id=str(r.id), display_name=r.full_name, roles=list(r.roles or []), active=bool(r.active),
                        main_staff_external_id=_sid(r.main_user_id),
                        updated_at=_iso(r.sort_ts)), key_parse=_int_key)

_list('/kpi-targets', read_key,
      lambda: select(KpiTarget, KpiTarget.set_at.label('sort_ts'), KpiTarget.id.label('sort_key')),
      lambda: KpiTarget.set_at, lambda: KpiTarget.id,
      lambda r, _: dict(external_id=str(r.KpiTarget.id), month=r.KpiTarget.month.strftime('%Y-%m'),
                        staff_external_id=_sid(r.KpiTarget.user_id), metric_key=r.KpiTarget.metric_key,
                        target=_qty(r.KpiTarget.target), updated_at=_iso(r.sort_ts)), key_parse=_int_key)


def _equipment_stmt():
    return (select(Equipment.serial, Equipment.product_code, Equipment.model_name, Equipment.customer_code, Equipment.site_id,
                   Equipment.warranty_until, Equipment.support_until, Equipment.active,
                   Equipment.updated_at.label('sort_ts'), Equipment.serial.label('sort_key'))
            .where(_not_test_customer(Equipment.customer_code),
                   or_(Equipment.product_code.is_(None), ~Equipment.product_code.in_(select(Product.code).where(Product.is_test.is_(True))))))


_list('/equipment', read_key, _equipment_stmt, lambda: Equipment.updated_at, lambda: Equipment.serial,
      lambda r, _: dict(external_id=r.serial, product_external_id=r.product_code, model_name=r.model_name or None,
                        customer_external_id=r.customer_code, site_external_id=_sid(r.site_id),
                        warranty_until=_day(r.warranty_until), support_until=_day(r.support_until), active=bool(r.active),
                        updated_at=_iso(r.sort_ts)))


def _contracts_stmt():
    c = ContractQuote
    return (select(c.id, c.number, c.customer_code, c.status, c.discount_pct, c.valid_until, c.apply_months, c.signed_on, c.apply_until,
                   c.stopped_at, c.sent_at, c.opened_count, c.updated_at.label('sort_ts'), c.id.label('sort_key'))
            .where(_not_test_customer(c.customer_code)))


_list('/contracts', read_key, _contracts_stmt, lambda: ContractQuote.updated_at, lambda: ContractQuote.id,
      lambda r, _: dict(external_id=str(r.id), number=r.number, customer_external_id=r.customer_code,
                        status=CONTRACT_STATUS.get(r.status, r.status.lower()), status_raw=r.status, discount_pct=r.discount_pct,
                        valid_until=_day(r.valid_until), apply_months=r.apply_months, signed_on=_day(r.signed_on),
                        apply_until=_day(r.apply_until), stopped_at=_iso(r.stopped_at), sent_at=_iso(r.sent_at),
                        opened_count=r.opened_count, updated_at=_iso(r.sort_ts)), key_parse=_int_key)

_list('/ink-calls', read_key,
      lambda: (select(CustomerInkCall.id, CustomerInkCall.customer_code, CustomerInkCall.result, CustomerInkCall.called_by,
                      CustomerInkCall.called_at.label('sort_ts'), CustomerInkCall.id.label('sort_key'))
               .where(_not_test_customer(CustomerInkCall.customer_code))),
      lambda: CustomerInkCall.called_at, lambda: CustomerInkCall.id,
      lambda r, _: dict(external_id=str(r.id), customer_external_id=r.customer_code, result=r.result.lower(), result_raw=r.result,
                        called_at=_iso(r.sort_ts), staff_external_id=_sid(r.called_by)), key_parse=_int_key)


def quick_quote_totals(lines) -> tuple[int | None, int | None]:
    """Tổng khoảng giá (đã gồm VAT) cộng từ các dòng đã lưu trên báo giá nhanh: dòng có giá (low/high hoặc price)."""
    low = high = 0
    found = False
    for ln in lines or []:
        if not isinstance(ln, dict) or ln.get('ok') is False:
            continue
        lo = ln.get('low', ln.get('price'))
        hi = ln.get('high', ln.get('price'))
        qty = ln.get('qty') if isinstance(ln.get('qty'), int) and ln.get('qty') > 0 else 1  # nhiều máy: giá mỗi máy × số lượng
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            low, high, found = low + int(lo) * qty, high + int(hi) * qty, True
    return (low, high) if found else (None, None)


def _qq_ts():
    return func.coalesce(QuickQuote.updated_at, QuickQuote.created_at)


def _qq_row(r, _):
    low, high = quick_quote_totals(r.lines)
    return dict(external_id=str(r.id), number=r.number, customer_external_id=r.customer_code, model_name=r.model_name,
                status=QUICK_STATUS.get(r.status, r.status.lower()), status_raw=r.status, ticket_external_id=_sid(r.ticket_id),
                total_low_with_vat=low, total_high_with_vat=high, created_at=_iso(r.created_at), decided_at=_iso(r.decided_at),
                updated_at=_iso(r.sort_ts))


_list('/quick-quotes', read_key,
      lambda: (select(QuickQuote.id, QuickQuote.number, QuickQuote.customer_code, QuickQuote.model_name, QuickQuote.status,
                      QuickQuote.ticket_id, QuickQuote.lines, QuickQuote.created_at, QuickQuote.decided_at,
                      _qq_ts().label('sort_ts'), QuickQuote.id.label('sort_key'))
               .where(_not_test_customer(QuickQuote.customer_code))),
      _qq_ts, lambda: QuickQuote.id, _qq_row, key_parse=_int_key)


# ======================= Tài chính (one_finance) =======================

_list('/suppliers', finance_key,
      lambda: select(Supplier.code, Supplier.name, Supplier.tax_code, Supplier.active, Supplier.updated_at.label('sort_ts'),
                     Supplier.code.label('sort_key')),
      lambda: Supplier.updated_at, lambda: Supplier.code,
      lambda r, _: dict(external_id=r.code, name=r.name, tax_code=(r.tax_code or '').strip() or None, active=bool(r.active),
                        updated_at=_iso(r.sort_ts)))


def _po_batch(session, rows):
    ids = [r.PurchaseOrder.id for r in rows]
    out = dict(lines={}, receipts={}, rlines={}, returns={}, tlines={})
    if not ids:
        return out
    for ln in session.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.order_id.in_(ids)).order_by(PurchaseOrderLine.order_id, PurchaseOrderLine.line_no)):
        out['lines'].setdefault(ln.order_id, []).append(ln)
    line_no = {ln.id: ln.line_no for v in out['lines'].values() for ln in v}
    rec = list(session.scalars(select(PurchaseReceipt).where(PurchaseReceipt.order_id.in_(ids)).order_by(PurchaseReceipt.id)))
    for r in rec:
        out['receipts'].setdefault(r.order_id, []).append(r)
    if rec:
        for ln in session.scalars(select(PurchaseReceiptLine).where(PurchaseReceiptLine.receipt_id.in_([r.id for r in rec])).order_by(PurchaseReceiptLine.id)):
            out['rlines'].setdefault(ln.receipt_id, []).append(dict(order_line_no=line_no.get(ln.order_line_id), quantity=_qty(ln.qty),
                                                                    unit_cost=int(ln.unit_cost), vat_rate=ln.vat_rate,
                                                                    amount=int(ln.amount), vat_amount=int(ln.vat_amount)))
    ret = list(session.scalars(select(PurchaseReturn).where(PurchaseReturn.order_id.in_(ids)).order_by(PurchaseReturn.id)))
    for r in ret:
        out['returns'].setdefault(r.order_id, []).append(r)
    if ret:
        for ln in session.scalars(select(PurchaseReturnLine).where(PurchaseReturnLine.return_id.in_([r.id for r in ret])).order_by(PurchaseReturnLine.id)):
            out['tlines'].setdefault(ln.return_id, []).append(dict(receipt_line_external_id=str(ln.receipt_line_id), quantity=_qty(ln.qty),
                                                                   unit_cost=int(ln.unit_cost), vat_rate=ln.vat_rate,
                                                                   amount=int(ln.amount), vat_amount=int(ln.vat_amount)))
    return out


def _po_row(r, b):
    o = r.PurchaseOrder
    return dict(
        external_id=str(o.id), number=o.number, supplier_external_id=o.supplier_code, order_date=_day(o.order_date),
        expected_date=_day(o.expected_date), status_raw=o.status, ordered_at=_iso(o.ordered_at), price_includes_vat=bool(o.price_includes_vat),
        subtotal=int(o.subtotal or 0), vat_total=int(o.vat_total or 0), total_with_vat=int(o.total or 0),
        created_at=_iso(o.created_at), updated_at=_iso(o.updated_at),
        lines=[dict(external_id=str(ln.id), line_no=ln.line_no, product_external_id=ln.product_code, warehouse_code=ln.warehouse_code,
                    quantity=_qty(ln.qty), unit_cost=int(ln.unit_cost), vat_rate=ln.vat_rate, amount=int(ln.amount),
                    vat_amount=int(ln.vat_amount), received_qty=_qty(ln.received_qty)) for ln in b['lines'].get(o.id, [])],
        receipts=[dict(external_id=str(x.id), date=_day(x.receipt_date), warehouse_code=x.warehouse_code, amount=int(x.amount),
                       vat_amount=int(x.vat_amount), total_with_vat=int(x.total), status_raw=x.status, voided_at=_iso(x.voided_at),
                       lines=b['rlines'].get(x.id, [])) for x in b['receipts'].get(o.id, [])],
        returns=[dict(external_id=str(x.id), number=x.number, receipt_external_id=str(x.receipt_id), date=_day(x.return_date),
                      warehouse_code=x.warehouse_code, amount=int(x.amount), vat_amount=int(x.vat_amount), total_with_vat=int(x.total),
                      status_raw=x.status, voided_at=_iso(x.voided_at), lines=b['tlines'].get(x.id, []))
                 for x in b['returns'].get(o.id, [])])


_list('/purchase-orders', finance_key,
      lambda: select(PurchaseOrder, PurchaseOrder.updated_at.label('sort_ts'), PurchaseOrder.id.label('sort_key')),
      lambda: PurchaseOrder.updated_at, lambda: PurchaseOrder.id, _po_row, batch=_po_batch, key_parse=_int_key)

_list('/supplier-payments', finance_key,
      lambda: select(SupplierPayment, SupplierPayment.updated_at.label('sort_ts'), SupplierPayment.id.label('sort_key')),
      lambda: SupplierPayment.updated_at, lambda: SupplierPayment.id,
      lambda r, _: dict(external_id=str(r.SupplierPayment.id), number=r.SupplierPayment.number,
                        supplier_external_id=r.SupplierPayment.supplier_code, purchase_order_external_id=_sid(r.SupplierPayment.order_id),
                        fund_code=r.SupplierPayment.fund_code, amount=int(r.SupplierPayment.amount),
                        paid_at=_day(r.SupplierPayment.paid_at), status_raw=r.SupplierPayment.status,
                        cash_doc_external_id=_sid(r.SupplierPayment.cash_doc_id), voided_at=_iso(r.SupplierPayment.voided_at),
                        updated_at=_iso(r.sort_ts)), key_parse=_int_key)


def _cash_row(r, _):
    d = r.CashDoc
    return dict(external_id=str(d.id), number=d.number, kind=d.kind, date=_day(d.doc_date), fund_code=d.fund_code,
                to_fund_code=d.to_fund_code, category_code=d.category_code, amount=int(d.amount),
                customer_external_id=d.customer_code, supplier_external_id=d.supplier_code, source_type=d.source_type,
                source_id=d.source_id, is_opening=bool(d.is_opening), status_raw=d.status, posted_at=_iso(d.posted_at),
                updated_at=_iso(d.updated_at))


_list('/cash-docs', finance_key,
      lambda: select(CashDoc, CashDoc.updated_at.label('sort_ts'), CashDoc.id.label('sort_key')).where(_not_test_customer(CashDoc.customer_code)),
      lambda: CashDoc.updated_at, lambda: CashDoc.id, _cash_row, key_parse=_int_key)


def _expense_row(r, _):
    e = r.ServiceExpense
    return dict(external_id=str(e.id), ticket_external_id=_sid(e.ticket_id), order_external_id=_sid(e.order_id),
                delivery_external_id=_sid(e.delivery_id), kind=e.kind, payer=e.payer, amount_with_vat=int(e.amount),
                cost=int(e.cost), vat_rate=e.vat_rate, status_raw=e.status, created_at=_iso(e.created_at),
                decided_at=_iso(e.decided_at), paid_at=_iso(e.paid_at), cash_doc_external_id=_sid(e.cash_doc_id),
                staff_external_id=_sid(e.technician_id), updated_at=_iso(e.updated_at))


_list('/service-expenses', finance_key,
      lambda: select(ServiceExpense, ServiceExpense.updated_at.label('sort_ts'), ServiceExpense.id.label('sort_key')),
      lambda: ServiceExpense.updated_at, lambda: ServiceExpense.id, _expense_row, key_parse=_int_key)

_list('/day-closings', finance_key,
      lambda: select(DayClosing.day, DayClosing.status, DayClosing.closed_at, DayClosing.unlocked_at,
                     DayClosing.updated_at.label('sort_ts'), DayClosing.day.label('sort_key')),
      lambda: DayClosing.updated_at, lambda: DayClosing.day,
      lambda r, _: dict(day=_day(r.day), status_raw=r.status, closed_at=_iso(r.closed_at), unlocked_at=_iso(r.unlocked_at),
                        updated_at=_iso(r.sort_ts)), key_parse=_date_key)


# Hoa hồng chỉ thêm dòng (trigger chặn sửa); dòng đổi khi tháng được khóa. Mốc đọc = muộn nhất (giờ tạo dòng, giờ khóa tháng).
def _commission_ts():
    return func.greatest(CommissionLine.created_at, func.coalesce(CommissionMonth.locked_at, CommissionLine.created_at))


def _commission_source(c):
    for kind, value in (('order', c.order_id), ('service_ticket', c.ticket_id), ('production', c.production_id), ('delivery', c.delivery_id)):
        if value is not None:
            return kind, str(value)
    return None, None


def _commission_row(r, _):
    c = r.CommissionLine
    kind, ident = _commission_source(c)
    return dict(external_id=str(c.id), month=c.month.strftime('%Y-%m'), staff_external_id=_sid(c.user_id), source=c.source,
                source_type=kind, source_external_id=ident, base=int(c.base), pct=_qty(c.pct), fixed_amount=int(c.fixed_amount),
                paid_ratio=_qty(c.paid_ratio), entitled=int(c.entitled), previous=int(c.previous), amount=int(c.amount),
                month_locked=r.locked_at is not None, created_at=_iso(c.created_at), updated_at=_iso(r.sort_ts))


_list('/commissions', finance_key,
      lambda: (select(CommissionLine, CommissionMonth.locked_at, _commission_ts().label('sort_ts'), CommissionLine.id.label('sort_key'))
               .outerjoin(CommissionMonth, CommissionMonth.month == CommissionLine.month)),
      _commission_ts, lambda: CommissionLine.id, _commission_row, key_parse=_int_key)


# Bảng lương: chỉ tổng theo tháng, không lương từng người. Mốc đọc = muộn nhất (giờ duyệt tháng, lần chi lương cuối).
def _payroll_sq():
    month_start = func.timezone('Asia/Ho_Chi_Minh', func.cast(PayrollLine.month, type_=PayrollLine.__table__.c.paid_at.type))
    agg = (select(PayrollLine.month.label('month'), func.count().label('people'), func.sum(PayrollLine.base_pay).label('base_pay'),
                  func.sum(PayrollLine.allowances).label('allowances'), func.sum(PayrollLine.commission).label('commission'),
                  func.sum(PayrollLine.bonus).label('bonus'), func.sum(PayrollLine.social_insurance).label('social_insurance'),
                  func.sum(PayrollLine.income_tax).label('income_tax'), func.sum(PayrollLine.advance).label('advance'),
                  func.sum(PayrollLine.other_deduction).label('other_deduction'), func.sum(PayrollLine.gross).label('gross'),
                  func.sum(PayrollLine.net).label('net'), func.count(PayrollLine.paid_at).label('paid_people'),
                  func.max(func.coalesce(PayrollLine.paid_at, month_start)).label('last_paid'))
           .group_by(PayrollLine.month).subquery())
    ts = func.greatest(agg.c.last_paid, func.coalesce(PayrollMonth.approved_at, agg.c.last_paid))
    return select(agg, PayrollMonth.approved_at, ts.label('sort_ts'), agg.c.month.label('sort_key')).outerjoin(
        PayrollMonth, PayrollMonth.month == agg.c.month).subquery()


def _payroll_list():
    def handler(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
                k: AiKey = Depends(finance_key), session: Session = Depends(get_session)):
        since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

        def build():
            sq = _payroll_sq()
            rows, nxt = _incremental(session, select(sq), sq.c.sort_ts, sq.c.sort_key, since, cur, lim, _date_key)
            items = [dict(month=r.month.strftime('%Y-%m'), people=int(r.people), base_pay=int(r.base_pay), allowances=int(r.allowances),
                          commission=int(r.commission), bonus=int(r.bonus), social_insurance=int(r.social_insurance),
                          income_tax=int(r.income_tax), advance=int(r.advance), other_deduction=int(r.other_deduction),
                          gross=int(r.gross), net=int(r.net), paid_people=int(r.paid_people), approved=r.approved_at is not None,
                          approved_at=_iso(r.approved_at), updated_at=_iso(r.sort_ts)) for r in rows]
            return _out(items, nxt)
        return _serve(session, k, '/payroll-monthly', _params(updated_since, cursor, lim), build)
    router.add_api_route('/payroll-monthly', handler, methods=['GET'], name='one_payroll_monthly')


_payroll_list()


# ---------- Sổ kho: chỉ thêm dòng, đọc theo id ----------

@router.get('/stock-movements')
def stock_movements(after_id: str | None = None, cursor: str | None = None, limit: str | None = None,
                    k: AiKey = Depends(finance_key), session: Session = Depends(get_session)):
    lim = _limit(limit)
    cur = decode_cursor(cursor, 1)
    start = 0
    if cur is not None:
        start = cur[0] if isinstance(cur[0], int) else -1
    elif after_id:
        start = int(after_id) if after_id.isdigit() else -1
    if start < 0:
        raise BusinessError('BAD_CURSOR', 'cursor/after_id không đúng.', status=422)

    def build():
        rows = list(session.execute(
            select(StockLedger, StockDoc.number, StockDoc.kind).join(StockDoc, StockDoc.id == StockLedger.doc_id)
            .join(Product, Product.code == StockLedger.product_code).where(StockLedger.id > start, Product.is_test.is_(False))
            .order_by(StockLedger.id).limit(lim + 1)))
        more = len(rows) > lim
        rows = rows[:lim]
        items = [dict(external_id=str(m.id), warehouse_code=m.warehouse_code, product_external_id=m.product_code,
                      doc_external_id=str(m.doc_id), doc_number=number, doc_kind=kind, line_no=m.line_no,
                      qty_in=_qty(m.qty_in), qty_out=_qty(m.qty_out), unit_cost=int(m.unit_cost), amount=int(m.amount),
                      balance_qty=_qty(m.balance_qty), balance_value=int(m.balance_value), at=_iso(m.at), is_reversal=bool(m.is_reversal))
                 for m, number, kind in rows]
        return _out(items, encode_cursor(rows[-1][0].id) if more and rows else None)
    return _serve(session, k, '/stock-movements', dict(after_id=after_id, cursor=bool(cursor), limit=lim), build)


# ---------- Ảnh chụp ----------

def _snapshot_page(session, stmt, key_cols, cursor, lim):
    if cursor is not None:
        stmt = stmt.where(key_cols[0] > cursor[0])
    rows = list(session.execute(stmt.order_by(key_cols[0]).limit(lim + 1)))
    more = len(rows) > lim
    return rows[:lim], more


@router.get('/funds')
def funds(cursor: str | None = None, limit: str | None = None, k: AiKey = Depends(finance_key), session: Session = Depends(get_session)):
    cur, lim = decode_cursor(cursor, 1), _limit(limit)

    def build():
        stmt = (select(Fund.code, Fund.name, Fund.kind, Fund.active, func.coalesce(FundBalance.balance, 0).label('balance'))
                .outerjoin(FundBalance, FundBalance.fund_code == Fund.code))
        rows, more = _snapshot_page(session, stmt, (Fund.code,), cur, lim)
        items = [dict(code=r.code, name=r.name, kind=r.kind, active=bool(r.active), balance=int(r.balance)) for r in rows]
        return _out(items, encode_cursor(rows[-1].code) if more and rows else None)
    return _serve(session, k, '/funds', dict(cursor=bool(cursor), limit=lim), build)


@router.get('/cash-categories')
def cash_categories(cursor: str | None = None, limit: str | None = None, k: AiKey = Depends(finance_key),
                    session: Session = Depends(get_session)):
    cur, lim = decode_cursor(cursor, 1), _limit(limit)

    def build():
        stmt = select(CashCategory.code, CashCategory.name, CashCategory.direction, CashCategory.pl_kind, CashCategory.pl_group,
                      CashCategory.active)
        rows, more = _snapshot_page(session, stmt, (CashCategory.code,), cur, lim)
        items = [dict(code=r.code, name=r.name, direction=r.direction, pl_kind=r.pl_kind, pl_group=r.pl_group or None,
                      active=bool(r.active)) for r in rows]
        return _out(items, encode_cursor(rows[-1].code) if more and rows else None)
    return _serve(session, k, '/cash-categories', dict(cursor=bool(cursor), limit=lim), build)


@router.get('/payables')
def payables(cursor: str | None = None, limit: str | None = None, k: AiKey = Depends(finance_key), session: Session = Depends(get_session)):
    """Công nợ NCC theo nhà cung cấp, đúng supplier_debts._balances() của màn Công nợ NCC:
    còn nợ = nợ đầu kỳ + nhập hàng − (trả hàng + đã trả)."""
    from .supplier_debts import _balances

    cur, lim = decode_cursor(cursor, 1), _limit(limit)

    def build():
        b = _balances().subquery()
        stmt = select(b).where(or_(b.c.opening != 0, b.c.received != 0, b.c.returned != 0, b.c.paid != 0))
        if cur is not None:
            stmt = stmt.where(b.c.supplier_code > cur[0])
        rows = list(session.execute(stmt.order_by(b.c.supplier_code).limit(lim + 1)))
        more = len(rows) > lim
        rows = rows[:lim]
        items = [dict(external_id=r.supplier_code, supplier_external_id=r.supplier_code, opening=int(r.opening), received=int(r.received),
                      returned=int(r.returned), paid=int(r.paid), remaining=int(r.remaining)) for r in rows]
        return _out(items, encode_cursor(rows[-1].supplier_code) if more and rows else None)
    return _serve(session, k, '/payables', dict(cursor=bool(cursor), limit=lim), build)


def _month(raw: str | None) -> date:
    if raw is None or not raw.strip():
        return datetime.now(TZ).date().replace(day=1)  # không truyền month: tháng hiện tại (giờ VN)
    try:
        return datetime.strptime((raw or '').strip(), '%Y-%m').date().replace(day=1)
    except ValueError:
        raise BusinessError('BAD_MONTH', 'month phải có dạng YYYY-MM, vd. 2026-11.', status=422)


def pl_monthly_data(session: Session, month: date) -> dict:
    """Một tháng trên màn Lãi lỗ (profit_report.summary_data, cùng hàm màn hình), rút gọn thành số."""
    from .profit_report import summary_data

    s = summary_data(session, month)
    return dict(
        month=month.strftime('%Y-%m'), revenue_deliveries=s['deliveries'], revenue_services=s['services'], revenue_returns=s['returns'],
        revenue=s['revenue'], cost=s['cost'], gross=s['gross'], gross_rate=s['rate'],
        payroll=dict(amount=s['payroll']['amount'], status=s['payroll']['status'], people=s['payroll']['people'],
                     source_month=s['payroll']['source'].strftime('%Y-%m') if s['payroll']['source'] else None),
        expenses=dict(amount=s['opex']['amount'], groups=[dict(code=r['code'], name=r['name'], group=r['group'] or None,
                                                                 documents=r['documents'], amount=r['amount']) for r in s['opex']['rows']]),
        damage=s['damage'], stock_count=dict(amount=s['stock_count']['amount'], shortage=s['stock_count']['shortage'],
                                             surplus=s['stock_count']['surplus'], documents=s['stock_count']['documents']),
        adjustments=dict(amount=int(s['adjustments']['amount']),
                                             items=[dict(name=a.name, group=a.pl_group or None, amount=int(a.amount))
                                                    for a in s['adjustments']['rows']]),
        before_director=s['before_director'], director_salary=s['director_salary'], net_profit=s['remaining'],
        owner_draws=s['owner']['amount'],
        cash=dict(income=s['cash']['income'], expense=s['cash']['expense'], net=s['cash']['net'],
                  receivable_change=s['cash']['receivable_change'], stock_change=s['cash']['stock_change']))


@router.get('/pl-monthly')
def pl_monthly(month: str | None = None, k: AiKey = Depends(finance_key), session: Session = Depends(get_session)):
    m = _month(month)

    def build():
        return dict(as_of=_iso(datetime.now(TZ)), **pl_monthly_data(session, m))
    return _serve(session, k, '/pl-monthly', dict(month=m.strftime('%Y-%m')), build)


