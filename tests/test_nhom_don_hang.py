"""Nhóm Zalo chung (TUẤN 28/12/2026): chào ngày mới 07:30 + đơn bán chốt / phiếu dịch vụ mới có số thứ tự theo ngày."""
from datetime import datetime

import pytest
from sqlalchemy import select

from app import nhom_don_hang as nd
from app.errors import BusinessError
from app.models import (AuditLog, Customer, CustomerPhone, SalesOrder, SalesOrderLine, ServiceStep, ServiceTicket, ZaloChat,
                        ZaloGroupFeed)


def at(s):
    return datetime.fromisoformat(s + '+07:00')


@pytest.fixture
def ppl(db, make_user, monkeypatch):
    monkeypatch.setattr(nd, 'get_settings', lambda: type('S', (), dict(group_feed=True, zalo_bot_token='x', work_days=(0, 1, 2, 3, 4, 5)))())
    p = {r: make_user('nd.' + r, r) for r in ('sales', 'director', 'dispatcher', 'technician')}
    p['sales'].full_name = 'Nguyễn Thị Thanh'
    p['technician'].full_name = 'Đoàn Cảnh Phong'
    db.add_all([Customer(code='KTD-000001', name='Công ty An Phú', address='12 Đường Số 1, Quận 10'),
                Customer(code='KTD-000009', name='Khách thử', is_test=True)])
    db.flush()
    db.add(CustomerPhone(customer_code='KTD-000001', phone='0900000001'))
    g = ZaloChat(chat_id='g-chung', chat_type='GROUP', display_name='Thành Đức', order_feed=True)
    db.add_all([g, ZaloChat(chat_id='g-khac', chat_type='GROUP', display_name='Nhóm khác')])
    db.commit()
    p['group'] = g
    return p


class Sent(list):
    def __call__(self, session, chat, text, user=None, kind='text', hold=True):
        self.append((chat.chat_id, text, kind, hold))


def order(db, p, n, when, status='DA_CHOT', customer='KTD-000001', lines=1, fulfillment='THO_GIAO', **kw):
    o = SalesOrder(number=f'DB-T-{n}', customer_code=customer, created_by=p['sales'].id, status=status, created_at=at(when),
                   confirmed_at=at(when) if status != 'NHAP' else None, confirmed_by=p['sales'].id, fulfillment=fulfillment,
                   subtotal=1000000, vat_total=0, total=1000000, receivable=1000000, **kw)
    o.lines = [SalesOrderLine(line_no=i + 1, kind='KHAC', description=f'Hộp mực {i + 1}', qty=2, unit='hộp', unit_price=500000,
                              vat_rate=0, amount=1000000, vat_amount=0) for i in range(lines)]
    db.add(o)
    db.commit()
    return o


def ticket(db, p, number, when, **kw):
    t = ServiceTicket(number=number, customer_code=kw.pop('customer', 'KTD-000001'), kind=kw.pop('kind', 'SUA_TAI_CHO'), symptom=kw.pop('symptom', 'Kẹt giấy, in mờ'),
                      status=kw.pop('status', 'MOI'), created_by=p['dispatcher'].id, created_at=at(when), **kw)
    db.add(t)
    db.flush()
    step(db, p, t, when, t.status, None)
    return t


def step(db, p, t, when, to, frm):
    t.status = to
    db.add(ServiceStep(ticket_id=t.id, action='x', from_status=frm, to_status=to, actor_id=p['dispatcher'].id,
                       assignee_id=t.assignee_id, at=at(when)))
    db.commit()


def test_chao_sang_mot_lan_ngay_lam_viec(db, ppl):
    sent = Sent()
    assert nd.run_once(db, at('2026-12-28T07:29'), sent) == 0
    assert nd.run_once(db, at('2026-12-28T07:30'), sent) == 1
    assert nd.run_once(db, at('2026-12-28T07:31'), sent) == 0
    assert [s[0] for s in sent] == ['g-chung']  # chỉ nhóm đã tích
    text = sent[0][1]
    assert 'CHÀO NGÀY MỚI · Thứ Hai 28/12/2026' in text and nd.slogan(at('2026-12-28T07:30').date()) in text
    assert sent[0][3] is False  # không vào tin gộp
    assert nd.run_once(db, at('2027-01-03T07:30'), sent) == 0  # Chủ nhật nghỉ
    assert nd.run_once(db, at('2026-12-29T10:05'), sent) == 0  # quá 10:00 thì bỏ


def greeted(db, *days):
    for d in days:
        nd.run_once(db, at(d + 'T07:30'), Sent())


def test_don_chot_va_phieu_moi_danh_so_theo_ngay(db, ppl):
    greeted(db, '2026-12-28', '2026-12-29')
    sent = Sent()
    order(db, ppl, 1, '2026-12-28T08:00', lines=5, promised_date=at('2026-12-28T00:00').date())
    ticket(db, ppl, 'DV-T-1', '2026-12-28T08:05', priority='GAP', assignee_id=ppl['technician'].id)
    order(db, ppl, 2, '2026-12-28T08:06', status='NHAP')  # nháp không gửi
    order(db, ppl, 3, '2026-12-28T08:07', customer='KTD-000009')  # khách thử không gửi
    ticket(db, ppl, 'DV-T-2', '2026-12-28T08:08', status='DA_HUY')  # đã hủy không gửi
    assert nd.run_once(db, at('2026-12-28T08:10'), sent) == 2
    a, b = sent[0][1], sent[1][1]
    assert a.startswith('#1 · 🛒 ĐƠN BÁN CHỐT · DB-T-1') and 'Công ty An Phú' in a and '2 × Hộp mực 1' in a
    assert 'và 2 dòng khác' in a and 'Thợ giao · hẹn 28/12' in a and 'Người chốt: Thanh' in a and '/don-ban/' in a
    assert 'Liên hệ: 0900000001' in a and 'Địa chỉ: 12 Đường Số 1, Quận 10' in a
    assert 'Thu khi giao: 1.000.000 đ' in a  # đơn thợ giao trả ngay: thợ cần biết thu bao nhiêu
    assert b.startswith('#2 · 🛠 PHIẾU DỊCH VỤ MỚI · DV-T-1') and 'Ưu tiên GẤP' in b and 'Thợ: Phong' in b and 'Kẹt giấy' in b
    assert 'Địa chỉ: 12 Đường Số 1' in b and '0900000001' in b
    assert len(sent) == 2  # phiếu tạo sẵn thợ: không gửi thêm tin Giao thợ
    assert nd.run_once(db, at('2026-12-28T08:11'), sent) == 0  # không gửi lại
    ticket(db, ppl, 'DV-T-3', '2026-12-28T09:00')
    nd.run_once(db, at('2026-12-28T09:01'), sent)
    assert sent[-1][1].startswith('#3 ') and 'Chưa giao thợ' in sent[-1][1]
    ticket(db, ppl, 'DV-T-4', '2026-12-29T08:00')  # ngày mới đếm lại từ 1
    nd.run_once(db, at('2026-12-29T08:01'), sent)
    assert sent[-1][1].startswith('#1 · 🛠')
    seqs = [r.seq for r in db.scalars(select(ZaloGroupFeed).where(ZaloGroupFeed.kind != 'CHAO', ZaloGroupFeed.seq.is_not(None)).order_by(ZaloGroupFeed.id))]
    assert seqs == [1, 2, 3, 1]


def test_viec_cu_va_chua_tich_nhom_khong_gui(db, ppl):
    greeted(db, '2026-12-28')
    sent = Sent()
    order(db, ppl, 5, '2026-12-28T06:00')  # quá 60 phút lúc bật: không dội tin cũ
    ppl['group'].order_feed = False
    db.commit()
    order(db, ppl, 6, '2026-12-28T08:00')
    assert nd.run_once(db, at('2026-12-28T08:01'), sent) == 0
    assert db.scalar(select(ZaloGroupFeed.id).where(ZaloGroupFeed.kind != 'CHAO')) is None
    ppl['group'].order_feed = True
    db.commit()
    assert nd.run_once(db, at('2026-12-28T08:02'), sent) == 1 and 'DB-T-6' in sent[0][1]


def test_chi_giam_doc_chon_nhom(db, ppl):
    other = db.scalar(select(ZaloChat).where(ZaloChat.chat_id == 'g-khac'))
    with pytest.raises(BusinessError):
        nd.set_groups(db, ppl['sales'], [str(other.id)])
    nd.set_groups(db, ppl['director'], [str(other.id)])
    assert [c.chat_id for c in nd.targets(db)] == ['g-khac']
    assert db.scalar(select(AuditLog).where(AuditLog.action == 'nhom_don_hang.group')) is not None


def test_trang_tro_ly_co_khung_nhom_chung(client, db, ppl):
    from test_web import service_login
    service_login(client, ppl['director'])
    html = client.get('/zalo/tro-ly?tab=gan').text
    assert 'Nhóm Zalo chung nhận tin đơn hàng' in html and 'CHÀO NGÀY MỚI' in html and 'action="/zalo/tro-ly/nhom-don"' in html


def test_ngoai_gio_gom_lai_gui_sau_tin_chao(db, ppl):
    sent = Sent()
    order(db, ppl, 7, '2026-12-28T20:00')
    assert nd.run_once(db, at('2026-12-28T20:01'), sent) == 0  # đã ghi chờ, chưa gửi
    assert db.scalar(select(ZaloGroupFeed).where(ZaloGroupFeed.key.like('don:%'))).sent_at is None
    assert nd.run_once(db, at('2026-12-29T07:30'), sent) == 2
    assert 'CHÀO NGÀY MỚI' in sent[0][1] and sent[1][1].startswith('#1 · ⏳ CHƯA XONG TỪ 28/12 · DB-T-7')


def test_giao_tho_xong_huy(db, ppl):
    greeted(db, '2026-12-28')
    sent = Sent()
    t = ticket(db, ppl, 'DV-T-9', '2026-12-28T08:00')
    nd.run_once(db, at('2026-12-28T08:01'), sent)
    t.assignee_id = ppl['technician'].id
    step(db, ppl, t, '2026-12-28T08:10', 'DA_GIAO', 'MOI')
    nd.run_once(db, at('2026-12-28T08:11'), sent)
    g = sent[-1][1]  # TUẤN 29/12: giao thợ gọn 3 dòng, không lặp SĐT/địa chỉ
    assert g.startswith('👷 GIAO THỢ · DV-T-9 → Phong\nSửa tại chỗ · Công ty An Phú') and '0900000001' not in g and len(g.splitlines()) == 3
    step(db, ppl, t, '2026-12-28T09:00', 'DANG_LAM', 'DA_GIAO')  # cùng thợ: không báo lại
    step(db, ppl, t, '2026-12-28T10:00', 'HOAN_THANH', 'DANG_LAM')
    nd.run_once(db, at('2026-12-28T10:01'), sent)
    assert len(sent) == 3 and sent[-1][1].startswith('✅ HOÀN THÀNH · DV-T-9') and 'Thợ: Phong' in sent[-1][1]
    t2 = ticket(db, ppl, 'DV-T-10', '2026-12-28T11:00')
    nd.run_once(db, at('2026-12-28T11:01'), sent)
    assert sent[-1][1].startswith('#2 · 🛠 PHIẾU DỊCH VỤ MỚI · DV-T-10')  # tin giao thợ/xong không chiếm số
    t2.status_reason = 'Khách đổi ý'
    step(db, ppl, t2, '2026-12-28T11:05', 'DA_HUY', 'MOI')
    nd.run_once(db, at('2026-12-28T11:06'), sent)
    assert sent[-1][1].startswith('❌ ĐÃ HỦY · DV-T-10') and 'Lý do: Khách đổi ý' in sent[-1][1]
    t3 = ticket(db, ppl, 'DV-T-11', '2026-12-28T20:00')  # tạo ngoài giờ rồi hủy luôn: sáng mai không báo gì
    step(db, ppl, t3, '2026-12-28T20:05', 'DA_HUY', 'MOI')
    nd.run_once(db, at('2026-12-28T20:06'), sent)
    n = len(sent)
    nd.run_once(db, at('2026-12-29T07:30'), sent)
    assert len(sent) == n + 1 and 'CHÀO NGÀY MỚI' in sent[-1][1]


def test_don_khong_can_tho_khong_len_nhom(db, ppl):
    """TUẤN 28/12 08:51: đơn bán tại quầy / khách tới lấy không lên nhóm, chỉ việc cần thợ."""
    greeted(db, '2026-12-28', '2026-12-29')
    sent = Sent()
    o = order(db, ppl, 12, '2026-12-28T08:00', fulfillment='TAI_QUAY')
    o.status, o.delivered_at, o.delivered_by = 'DA_GIAO', at('2026-12-28T08:00'), ppl['sales'].id
    db.commit()
    order(db, ppl, 13, '2026-12-28T08:00', fulfillment='KHACH_LAY_SAU')
    order(db, ppl, 14, '2026-12-28T08:00', fulfillment='VAN_CHUYEN')
    assert nd.run_once(db, at('2026-12-28T08:01'), sent) == 0
    assert nd.morning_list(db, at('2026-12-29T07:30').date()) == []


def test_tho_giao_toi_nha_xe_co_ghi_chu(db, ppl):
    """TUẤN 28/12 09:53: gửi nhà xe là thợ giao tới nhà xe: tin Thợ giao kèm ghi chú đơn (tên nhà xe, giờ xe)."""
    greeted(db, '2026-12-28')
    sent = Sent()
    order(db, ppl, 14, '2026-12-28T08:00', payment_term='CONG_NO', note='Gửi nhà xe Thịnh Phát, xe 14h',
          delivery_address='Bến xe Miền Tây')
    assert nd.run_once(db, at('2026-12-28T08:01'), sent) == 1
    a = sent[0][1]
    assert 'Giao: Thợ giao' in a and 'Địa chỉ: Bến xe Miền Tây' in a and 'Ghi chú: Gửi nhà xe Thịnh Phát, xe 14h' in a
    assert 'Thu khi giao' not in a


def test_sang_uu_tien_hen_hom_nay_roi_viec_cu_hen_sau_chua_len(db, ppl):
    greeted(db, '2026-12-28')
    sent = Sent()
    cu = ticket(db, ppl, 'DV-T-20', '2026-12-28T10:00', assignee_id=ppl['technician'].id, status='DA_GIAO')
    hen = order(db, ppl, 21, '2026-12-28T10:00', promised_date=at('2026-12-29T00:00').date())
    sau = ticket(db, ppl, 'DV-T-22', '2026-12-28T10:30', appointment_at=at('2026-12-30T09:00'))
    nd.run_once(db, at('2026-12-28T10:31'), sent)
    assert [x[1].split('\n')[0] for x in sent] == ['#1 · 🛠 PHIẾU DỊCH VỤ MỚI · DV-T-20']  # hẹn ngày sau chưa lên
    sent.clear()
    nd.run_once(db, at('2026-12-29T07:30'), sent)
    heads = [x[1].split('\n')[0] for x in sent]
    assert heads == ['☀️ CHÀO NGÀY MỚI · Thứ Ba 29/12/2026', '#1 · 📅 HẸN HÔM NAY · DB-T-21', '#2 · ⏳ CHƯA XONG TỪ 28/12 · DV-T-20']
    assert 'Đã giao thợ' in sent[2][1]
    nd.run_once(db, at('2026-12-29T09:00'), sent)
    assert len(sent) == 3  # không lên lại trong ngày
    sent.clear()
    nd.run_once(db, at('2026-12-30T07:30'), sent)
    heads = [x[1].split('\n')[0] for x in sent]
    assert heads[1] == '#1 · 📅 HẸN HÔM NAY · DV-T-22' and heads[2:] == ['#2 · ⏳ CHƯA XONG TỪ 28/12 · DB-T-21', '#3 · ⏳ CHƯA XONG TỪ 28/12 · DV-T-20']


def test_mau_muc_dinh_ky_va_gui_mau_vao_zalo_giam_doc(db, ppl, monkeypatch):
    from app import zalo_bot
    from app.models import PartRequest, Product
    from app.part_requests import INK_REASON
    db.add(Product(code='TD-0002', name='Hộp mực 12A', group_name='Mực', unit='hộp'))
    t = ticket(db, ppl, 'DV-T-30', '2026-12-28T08:00', symptom='Nạp mực định kỳ 2 máy')
    t.kind = 'MUC_DINH_KY'
    db.add(PartRequest(number='YC-T-1', ticket_id=t.id, requester_id=ppl['dispatcher'].id, product_code='TD-0002', qty=2,
                       reason=INK_REASON, status='CHO_CAP'))
    db.commit()
    text = nd.ticket_text(db, t, 4)
    assert text.startswith('#4 · 🛠 PHIẾU DỊCH VỤ MỚI · DV-T-30') and '\nMực định kỳ\n' in text
    assert 'Mực: 2 × Hộp mực 12A' in text and 'Yêu cầu: Nạp mực định kỳ 2 máy' in text and 'Lỗi:' not in text
    me = ZaloChat(chat_id='u-gd', chat_type='PRIVATE', display_name='GĐ', user_id=ppl['director'].id)
    db.add(me)
    db.commit()
    sent = Sent()
    monkeypatch.setattr(zalo_bot, 'send_text', sent)
    with pytest.raises(BusinessError):
        nd.send_sample_to_me(db, ppl['sales'])
    assert nd.send_sample_to_me(db, ppl['director']) == 2
    assert all(c == 'u-gd' and b.startswith('[MẪU THỬ]') for c, b, *_ in sent)
    assert 'DV-T-30' in sent[1][1]
    assert db.scalar(select(ZaloGroupFeed.id).where(ZaloGroupFeed.key.like('dv:%'))) is None  # không ghi nhật ký nhóm


def test_tin_sang_hang_mot_dong(db, ppl):
    o = order(db, ppl, 40, '2026-12-27T08:00', lines=12)
    text = nd.order_text(db, o, 1, '📅 HẸN HÔM NAY')
    assert 'Hàng: 2 × Hộp mực 1 + 11 mã khác (tổng 24)' in text and 'Hộp mực 2' not in text and 'dòng khác' not in text
    one = order(db, ppl, 41, '2026-12-27T08:00', lines=1)
    assert 'Hàng: 2 × Hộp mực 1\n' in nd.order_text(db, one, 2, '📅 HẸN HÔM NAY')


def test_khach_mang_toi_va_tho_tu_len_phieu(db, ppl):
    greeted(db, '2026-12-28')
    sent = Sent()
    a = ticket(db, ppl, 'DV-T-50', '2026-12-28T09:00', counter_intake=True)
    a.kind = 'MANG_VE'
    b = ticket(db, ppl, 'DV-T-51', '2026-12-28T09:01', tech_created=True, assignee_id=ppl['technician'].id, status='DA_NHAN')
    b.created_by = ppl['technician'].id
    db.commit()
    nd.run_once(db, at('2026-12-28T09:02'), sent)
    assert sent[0][1].startswith('#1 · 🛠 PHIẾU DỊCH VỤ MỚI · DV-T-50') and '\nKhách mang máy tới\n' in sent[0][1]
    assert sent[1][1].startswith('#2 · 🛠 PHIẾU DỊCH VỤ MỚI · DV-T-51') and 'Phong tự lên phiếu' in sent[1][1]
    assert len(sent) == 2


def test_phieu_san_xuat_moi_va_xong_khong_danh_so(db, ppl):
    """TUẤN 28/12: "đơn sản xuất có chưa?" → báo phiếu SX mới + hoàn thành, không số, không lên tin sáng."""
    from app.models import Product, ProductionOrder, Warehouse
    greeted(db, '2026-12-28', '2026-12-29')
    db.add_all([Product(code='TD-0100', name='Hộp mực 85A đổ lại'), Warehouse(code='K58', name='Kho 58')])
    db.commit()
    sx = ProductionOrder(number='SX-T-1', kind='DO_MUC', product_code='TD-0100', qty_plan=10, to_warehouse_code='K58',
                         technician_id=ppl['technician'].id, created_by=ppl['dispatcher'].id, created_at=at('2026-12-28T08:00'),
                         note='Đổ gấp cho khách An Phú')
    db.add(sx)
    db.commit()
    sent = Sent()
    assert nd.run_once(db, at('2026-12-28T08:05'), sent) == 1
    a = sent[0][1]
    assert a.startswith('🏭 PHIẾU SẢN XUẤT MỚI · SX-T-1') and 'Loại: Đổ mực' in a and 'Hàng: 10 × Hộp mực 85A đổ lại' in a
    assert 'Thợ: Phong' in a and 'Ghi chú: Đổ gấp' in a and '/san-xuat/SX-T-1' in a and not a.startswith('#')
    sx.status, sx.qty_good, sx.qty_scrap, sx.finished_at, sx.no_material_reason = 'HOAN_THANH', 9, 1, at('2026-12-28T10:00'), 'thử'
    db.commit()
    nd.run_once(db, at('2026-12-28T10:01'), sent)
    assert sent[-1][1].startswith('✅ SẢN XUẤT XONG · SX-T-1') and 'Kết quả: 9 tốt · 1 hỏng' in sent[-1][1]
    assert db.scalar(select(ZaloGroupFeed.seq).where(ZaloGroupFeed.key == f'sx:{sx.id}')) is None
    assert all(o[0] != 'sx' for o in nd.morning_list(db, at('2026-12-29T07:30').date()))


def test_phieu_chua_chon_loai_khong_ghi_dich_vu(db, ppl):
    """TUẤN 29/12: phiếu chưa chọn loại không ghi chữ "Dịch vụ"; hẹn + thợ một dòng; bỏ mã KTD."""
    greeted(db, '2026-12-28')
    sent = Sent()
    ticket(db, ppl, 'DV-T-50', '2026-12-28T08:00', kind=None, appointment_at=at('2026-12-28T08:46'))
    nd.run_once(db, at('2026-12-28T08:01'), sent)
    a = sent[0][1].splitlines()
    assert a[1] == 'Khách: Công ty An Phú' and 'Hẹn 08:46 28/12 · Chưa giao thợ' in a
