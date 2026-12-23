"""Khung "Giao tới" của đơn bán (TUẤN duyệt mẫu 23/12/2026): địa chỉ chính, địa điểm đã lưu của khách, địa chỉ khác.

Chỉ đọc để vẽ màn hình; ghi nằm ở sales_orders._ship_to.
"""
from sqlalchemy import select

from ..models import Customer, CustomerSite, SalesOrder
from . import picked


def context(session, user, customer, current_site_id=None, order_id=None):
    if customer is None:
        return None
    sites = list(session.scalars(select(CustomerSite).where(CustomerSite.customer_code == customer.code,
                 CustomerSite.active.is_(True)).order_by(CustomerSite.id)))
    # Địa điểm đã ngừng nhưng đơn đang gắn: vẫn hiện để không tự đổi chỗ giao.
    if current_site_id and all(s.id != current_site_id for s in sites):
        site = session.get(CustomerSite, current_site_id)
        if site is not None and site.customer_code == customer.code:
            sites.append(site)
    last = session.execute(select(SalesOrder.id, SalesOrder.delivery_site_id).where(SalesOrder.customer_code == customer.code,
                           SalesOrder.status != 'DA_HUY', SalesOrder.fulfillment.in_(('THO_GIAO', 'VAN_CHUYEN')),
                           SalesOrder.id != (order_id or 0))
                           .order_by(SalesOrder.id.desc()).limit(1)).first()
    card = picked.customer_cards(session, user, [customer]).get(customer.code) or {}
    return dict(sites=sites, last=None if last is None else str(last.delivery_site_id or ''),
                main=dict(address=customer.address or '', contact=card.get('contact', ''), phone=(card.get('phone') or '').split(' · ')[0]))


def for_code(session, user, code):
    return context(session, user, session.get(Customer, code) if code else None)
