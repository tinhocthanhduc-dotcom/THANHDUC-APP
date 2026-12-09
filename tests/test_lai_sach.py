"""B2 làm sạch lãi (TUẤN duyệt mẫu 09/12/2026): phiếu SX có định mức không hoàn thành không vật tư, xuất vật tư từ kho nội bộ,
ô Lãi chưa sạch + thành phẩm tồn giá vốn 0 trên báo cáo Lãi gộp."""
from datetime import datetime, timedelta, UTC
from decimal import Decimal

from app import production as svc, production_bom as bom, purchase_reports, stock_docs, stock_posting
from app.models import Customer, ServiceLine, ServiceTicket, StockDoc
from app.schemas import ProductionComplete, ProductionIn, StockDocIn
from test_production import shop, receive, err, JAN  # noqa: F401
from test_my_work import people, purchase_people  # noqa: F401
from test_technician_stock import held  # noqa: F401
from test_web import service_login


def bare(db, shop, qty=10):
    p = shop[0]
    row = svc.create(db, p['technician'], ProductionIn(kind='DO_MUC', product_code='TD-0100', qty_plan=qty, to_warehouse_code='K58', lines=[]))
    svc.start(db, p['technician'], row.id, row.version)
    return row


def test_bom_blocks_no_material_and_fills_page(db, client, shop):  # noqa: F811
    p = shop[0]
    bom.save(db, p['warehouse'], 'TD-0100', [('TD-0102', '1')])
    row = bare(db, shop, 2)
    err('BOM_REQUIRED', svc.complete, db, p['technician'], row.id,
        ProductionComplete(version=row.version, qty_good=2, qty_scrap=0, confirm_no_material=True, no_material_reason='Quên ghi'))
    service_login(client, p['technician'])
    page = client.get('/san-xuat/' + row.number).text
    assert 'data-bom-fill' in page and 'theo định mức' in page and 'name="from_warehouse_code"' in page
    db.refresh(row)
    done = svc.complete(db, p['technician'], row.id, ProductionComplete(version=row.version, qty_good=2, qty_scrap=0,
                                                                         lines=[dict(product_code='TD-0102', qty_used=2)]))
    assert done.status == 'HOAN_THANH' and done.material_cost == 180000 and done.unit_cost == 90000


def test_issue_from_shop_warehouse(db, shop):  # noqa: F811
    p, a, _, _ = shop
    d = stock_docs.create(db, p['warehouse'], StockDocIn(kind='PN', warehouse_code='K58', supplier_code='NCC-0001', doc_date=JAN,
                                                         lines=[dict(product_code='TD-0103', qty=3, unit_cost=50000)]))
    stock_posting.post(db, p['warehouse'], d.id, d.version)
    row = bare(db, shop, 3)
    err('BAD_WAREHOUSE', svc.complete, db, p['technician'], row.id,
        ProductionComplete(version=row.version, qty_good=3, lines=[dict(product_code='TD-0103', qty_used=3)], from_warehouse_code='KHONG-CO'))
    db.refresh(row)
    done = svc.complete(db, p['technician'], row.id, ProductionComplete(version=row.version, qty_good=3,
                                                                         lines=[dict(product_code='TD-0103', qty_used=3)], from_warehouse_code='K58'))
    assert done.from_warehouse_code == 'K58' and done.material_cost == 150000
    assert db.get(StockDoc, done.px_doc_id).warehouse_code == 'K58'


def test_report_flags_zero_cost(db, client, shop):  # noqa: F811
    p = shop[0]
    row = bare(db, shop, 4)
    row = svc.complete(db, p['technician'], row.id, ProductionComplete(version=row.version, qty_good=4, qty_scrap=0,
                                                                        confirm_no_material=True, no_material_reason='Vật tư cũ'))
    receive(db, shop, row, qty=4)
    bom.save(db, p['warehouse'], 'TD-0100', [('TD-0102', '1')])
    stock = purchase_reports.zero_cost_stock(db, p['director'])
    assert [(r['code'], r['qty'], r['estimate']) for r in stock] == [('TD-0100', Decimal(4), 90000)]
    # Mực định kỳ có thu tiền mà không có dòng hộp mực: lãi chưa sạch.
    if db.get(Customer, 'KTD-000001') is None:
        db.add(Customer(code='KTD-000001', name='Khách B2', search_text='khach b2')); db.flush()
    now = datetime.now(UTC)
    t = ServiceTicket(number='DV-B2-1', customer_code='KTD-000001', kind='MUC_DINH_KY', symptom='Giao mực', status='HOAN_THANH', assignee_id=p['technician'].id,
                      billing='THU_TIEN', priced_at=now, subtotal=500000, vat_total=0, total=500000, receivable=500000, created_by=p['director'].id)
    db.add(t); db.flush()
    db.add(ServiceLine(ticket_id=t.id, line_no=1, kind='PHI', description='Mực định kỳ', qty=1, unit_price=500000, amount=500000, vat_amount=0))
    db.commit()
    day = now.astimezone(purchase_reports.TZ).date()
    u = purchase_reports.unclean(db, p['director'], day - timedelta(days=1), day)
    assert u['n'] == 1 and u['revenue'] == 500000 and u['rows'][0]['why'] == 'Không ghi hộp mực' and u['groups'][0]['label'] == 'Mực định kỳ'
    service_login(client, p['director'])
    page = client.get(f'/bao-cao-mua-hang?tab=lai-gop&from={(day - timedelta(days=1)).isoformat()}&to={day.isoformat()}').text
    assert 'data-unclean' in page and 'Lãi chưa sạch' in page and 'DV-B2-1' in page and 'data-zero-stock' in page
