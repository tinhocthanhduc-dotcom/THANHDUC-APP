"""Kho phụ trách (TUẤN 24/12/2026): thủ kho chỉ làm phiếu trên kho công ty mình phụ trách; giám đốc làm mọi kho.

Áp dụng cho cấp linh kiện (part_requests.supply) và phiếu kho thủ công (chuyển kho, kiểm kê, nhập, xuất).
Phiếu sinh tự động từ chứng từ khác (giao hàng, nhận đơn mua...) không đi qua đây.
"""
from sqlalchemy import select

from .errors import BusinessError
from .models import Warehouse
from .security import has_role


def allowed(user):
    """None = giám đốc, mọi kho; còn lại đúng danh sách kho phụ trách (rỗng = chưa khai)."""
    if has_role(user, 'director'):
        return None
    return list(user.warehouse_codes or []) if has_role(user, 'warehouse') else []


def check(user, warehouse_code):
    codes = allowed(user)
    if codes is None:
        return
    if not codes:
        raise BusinessError('NO_WAREHOUSE_ASSIGNED', 'Chưa khai kho phụ trách. Nhờ giám đốc khai ở Tài khoản nhân viên rồi mới làm được.', status=403)
    if warehouse_code not in codes:
        raise BusinessError('WAREHOUSE_NOT_YOURS', f'Kho {warehouse_code} do người khác phụ trách.',
                            {'warehouse_code': warehouse_code, 'yours': codes}, status=403)


def check_doc(session, user, kind, warehouse_code, to_warehouse_code=None):
    """Phiếu kho thủ công: kho công ty bị trừ/đếm phải là kho mình. Chuyển kho: kho đi là của mình
    (chuyển sang kho người khác được); hàng từ kho thợ/kho lỗi về kho công ty thì kho nhận phải là của mình."""
    if allowed(user) is None:
        return
    kinds = dict(session.execute(select(Warehouse.code, Warehouse.kind).where(
        Warehouse.code.in_([c for c in (warehouse_code, to_warehouse_code) if c]))).all())
    target = warehouse_code if kinds.get(warehouse_code) == 'KHO' else None
    if kind == 'CK' and target is None and kinds.get(to_warehouse_code) == 'KHO':
        target = to_warehouse_code
    if target:
        check(user, target)
