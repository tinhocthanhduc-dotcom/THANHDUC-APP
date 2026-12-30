"""U2: chỉ đọc nhóm việc và dẫn tới chứng từ có sẵn."""
from urllib.parse import urlencode

from fastapi import Request

from .. import payroll, attendance, alerts, my_work, quotes, service_tickets, work_watch
from ..security import has_role
from ..errors import BusinessError
from . import render, nav
from .services import STATUSES as SERVICE_STATUSES
from .orders import STATUSES as ORDER_STATUSES
from .quotes import STATUSES as QUOTE_STATUSES
from .purchases import STATUSES as PURCHASE_STATUSES
from .receipts import STATUSES as RECEIPT_STATUSES
from ..service_expenses import STATUSES as EXPENSE_STATUSES

LABELS = dict(web_request={'CHO':'Cần trả lời'},zalo_inbox={'XONG':'Cần trả lời','LOI':'AI chưa đọc được'},zalo_draft={'CHO':'Chờ duyệt'},customer_message={'CHO':'Chờ gửi','DA_GUI':'Khách trả lời'},device_report={'MO':'Chờ sửa'},production={'MOI':'Mới','DANG_LAM':'Đang làm','HOAN_THANH':'Chờ nhập kho','DA_NHAP':'Đã nhập kho','DA_HUY':'Đã hủy'},supplier_debt={'CON_NO':'Còn nợ'},pending_supplier_return={'CHO_DUYET':'Chờ duyệt'},pending_disposition={'CHO_DUYET':'Chờ duyệt'},stock_doc={'NHAP':'Chờ duyệt'},technician_return={'CHO_NHAN':'Chờ nhận','DA_NHAN':'Đã nhận','DA_HUY':'Đã hủy'},refund={'CHO_DUYET':'Chờ duyệt','DA_CHI':'Đã chi','TU_CHOI':'Từ chối'}, delivery=ORDER_STATUSES, service=SERVICE_STATUSES, order=ORDER_STATUSES, quote=QUOTE_STATUSES,
              purchase=PURCHASE_STATUSES, receipt=RECEIPT_STATUSES, stock={'SAP_HET':'Sắp hết'}, part={'CHO_CAP':'Chờ cấp'}, custody={'THO_GIU':'Thợ giữ','CHO_NHAN':'Chờ nhận'}, expense=EXPENSE_STATUSES, invoice={'CHO_XUAT':'Chờ xuất'})
# Khuôn 1: nhãn nút hành động trên thẻ việc, theo nhóm. Chỉ là chữ; link vẫn do my_work quyết định.
VERBS = dict(invoices_pending='Xuất hóa đơn',production_work='Làm hàng',production_receive='Nhận vào kho',service_workshop='Xử lý tại xưởng',supplier_debts_due='Trả tiền', parts_pending='Cấp linh kiện', delivery_handover='Bàn giao cho thợ', delivery_unclaimed='Giao thợ', orders_waiting='Giao hàng', orders_pickup_late='Giao hàng',
    technician_returns='Nhận trả', purchases_waiting='Nhận hàng', machines_warehouse='Nhận máy', machines_pending='Nhận máy', machines_held='Xem máy',
    stock_low='Lập đơn mua', receipts_pending='Xác nhận', refunds_pending='Duyệt hoàn tiền', pending_destruction='Duyệt hủy', stock_counts_pending='Duyệt kiểm kê',
    pending_supplier_returns='Duyệt trả NCC', receipts_rejected='Làm lại báo thu', quotes_open='Mở báo giá', quotes_accepted='Tạo đơn', orders_draft='Mở đơn',
    orders_unreported='Báo thu', orders_deposit='Thu cọc', service_return_ready='Hẹn trả máy', service_unassigned='Giao thợ', service_close='Xem', service_unreported='Báo thu', device_reports='Sửa máy', zalo_ticket_drafts='Duyệt', zalo_inbox='Xử lý', web_requests='Gọi khách', customer_messages_waiting='Xem và gửi', customer_message_replies='Xem trả lời')
# Biểu tượng đầu khung nhóm việc: theo phân hệ của nhóm (chỉ trang trí).
ICON_BY = (('supplier_debt','Tài chính'),('receipt','Tài chính'),('refund','Tài chính'),('quote','Bán hàng'),('order','Bán hàng'),('delivery','Bán hàng'),
    ('service','Dịch vụ'),('machine','Dịch vụ'),('purchase','Mua hàng'))
# Dòng nhắc dưới tên nhóm; nhóm không có ở đây thì để trống.
HINTS = dict(web_requests='Khách vừa gửi form trên website, gọi hoặc nhắn trong 5 phút', supplier_debts_due='NCC còn nợ, cũ nhất lên đầu', receipts_pending='Kiểm tra tiền đã về rồi xác nhận', parts_pending='Thợ đang chờ linh kiện', quotes_open='Gọi lại khách trước khi hết hạn', quotes_accepted='Khách đã chốt, tạo đơn để giữ hàng',
    orders_unreported='Thu tiền và báo thu', orders_waiting='Soạn hàng và giao', orders_draft='Hoàn tất rồi xác nhận đơn', service_unassigned='Chọn thợ cho phiếu', delivery_unclaimed='Thợ vẫn thấy đơn, giao ngay nếu cần', service_return_ready='Chọn thợ và giờ trả máy',
    purchases_waiting='Nhận hàng khi NCC giao', receipts_rejected='Sửa và gửi lại báo thu', stock_low='Cân nhắc đặt thêm hàng', stock_counts_pending='Xem số đếm rồi duyệt ghi sổ', device_reports='Sửa thông tin máy rồi bấm Đã xử lý', zalo_ticket_drafts='Bot ghi từ tin Zalo: Tạo phiếu hoặc Bỏ nháp', zalo_inbox='Trưởng nhóm AI đọc tin khách, giao bạn trả lời trong 30 phút',
    customer_messages_waiting='Xem lại tin rồi gửi khách hoặc bỏ', customer_message_replies='Khách đã nhắn lại vào Zalo công ty')
# Đợt 6: gom nhóm việc theo phân hệ, mỗi phân hệ một khung có vạch màu riêng (chỉ trình bày).
AREAS = (('sv', 'Dịch vụ', 'Phiếu sửa máy, giao thợ, máy khách'), ('sa', 'Bán hàng', 'Báo giá, đơn bán, tiền khách'),
    ('kh', 'Kho · mua hàng', 'Giao hàng, nhận hàng, linh kiện, tồn thấp'), ('tc', 'Tài chính', 'Xác nhận tiền, hoàn tiền, trả NCC'))
AREA_OF = dict(web_requests='sa', invoices_pending='tc', device_reports='sv', zalo_ticket_drafts='sv', zalo_inbox='sa', customer_messages_waiting='sa', customer_message_replies='sa', supplier_debts_due='tc', refunds_pending='tc', receipts_pending='tc',
    quotes_open='sa', quotes_accepted='sa', orders_cancel_requested='sa', orders_draft='sa', orders_unreported='sa', orders_deposit='sa',
    receipts_rejected='sa', orders_pickup_late='sa', technician_deliveries='sa',
    delivery_unclaimed='sv', delivery_handover='kh', parts_pending='kh', technician_returns='kh', purchases_waiting='kh', stock_low='kh', machines_warehouse='kh',
    pending_destruction='kh', pending_supplier_returns='kh', stock_counts_pending='kh')


def _disposal_pending(session,user):
    """Hủy hàng chờ duyệt trong hạn mức của kế toán (giám đốc đã có nhóm riêng trong Việc của tôi)."""
    from .. import approval_limits
    if has_role(user,'director') or not has_role(user,'finance'):return 0
    return sum(1 for r in approval_limits.for_user(session,user) if r['key']=='HUY_HANG')


def _area(user, key):
    if key == 'orders_waiting':return 'kh' if has_role(user, 'warehouse') else 'sa'
    return AREA_OF.get(key, 'sv' if key.startswith(('service_', 'machines_')) else 'kh')


NOTICES = {'done':'Đã hoàn tất bước này.', 'confirmed':'Đã xác nhận báo thu.', 'rejected':'Đã từ chối báo thu.', 'tai-dong':'Đã lưu.'}


# Mẫu ưu tiên (2026-10-25): ba khung theo độ gấp thay cho khung theo phân hệ.
# Làm ngay: việc có khách/thợ đang chờ hoặc có hẹn; mọi dòng quá hạn của nhóm khác cũng kéo lên đây.
URGENT = ('web_requests', 'zalo_inbox', 'service_appointment_overdue', 'service_goods_short', 'service_today', 'service_unassigned', 'service_assigned', 'service_return_ready',
    'orders_pickup_late', 'orders_cancel_requested', 'technician_deliveries', 'delivery_handover', 'delivery_unclaimed', 'orders_waiting',
    'parts_pending', 'machines_pending', 'machines_warehouse')
# Tiền · làm sau: báo thu, xác nhận thu, trả NCC; gập sẵn khi còn việc gấp.
MONEY = ('orders_unreported', 'service_unreported', 'receipts_pending', 'expenses_pending', 'expenses_unpaid', 'invoices_pending', 'supplier_debts_due')
WHY = dict(web_requests='Khách gửi form web', zalo_inbox='Khách nhắn Zalo', service_appointment_overdue='Hẹn ngày trước', service_today='Hẹn hôm nay', service_unassigned='Chưa giao thợ',
    service_assigned='Chờ nhận việc', service_return_ready='Khách chờ máy', orders_pickup_late='Hẹn lấy quá ngày',
    orders_cancel_requested='Đề nghị hủy', technician_deliveries='Cần giao', delivery_handover='Bàn giao thợ', delivery_unclaimed='Chưa ai nhận',
    orders_waiting='Chờ giao', parts_pending='Thợ chờ linh kiện', machines_pending='Chờ nhận máy', machines_warehouse='Chờ nhận máy',
    service_ws_check='Máy mới về', service_ws_quote='Chờ duyệt giá', service_ws_reply='Chờ khách trả lời', service_ws_repair='Cần sửa ở xưởng', service_ws_close='Thợ báo sửa xong', service_ws_failed='Không sửa được')
# Mua hàng chưa phải gấp (TUẤN 2026-10-26): dòng "quá hạn" của các nhóm này (vd. tồn bằng 0) không kéo lên Làm ngay,
# nhóm nằm cuối khung Trong ngày.
CALM = ('stock_low', 'purchases_waiting', 'pending_supplier_returns')
AREA_NAMES = {code: name for code, name, _ in AREAS}
BANDS = ('now', 'day', 'money', 'kho')
# Đợt 6 tối ưu thao tác (TUẤN duyệt mẫu 18/11/2026): thủ kho thấy việc kho xếp theo thứ tự làm trong ngày.
KHO_STEPS = (('1. Giao hàng', 'Đơn đã chốt, hẹn sớm nhất trước', ('orders_pickup_late', 'orders_waiting', 'delivery_handover')),
    ('2. Cấp linh kiện', 'Thợ đang chờ', ('parts_pending', 'service_goods_short')),
    ('3. Nhận hàng', 'Hàng về, máy về, thợ trả, thành phẩm', ('purchases_waiting', 'machines_warehouse', 'technician_returns', 'production_receive')),
    ('4. Còn lại', 'Không gấp', ('stock_low', 'service_ws_check', 'service_ws_close')))
KHO_KEYS = {k for _, _, keys in KHO_STEPS for k in keys}
SHOWN = 5
NOW_SHOWN = 15


def _band(key):
    return 'now' if key in URGENT else 'money' if key in MONEY else 'day'


def _when(row, key, now):
    """Chữ đậm đầu dòng Làm ngay: trễ bao lâu, hẹn mấy giờ, hoặc lý do gấp."""
    due, appt = row.get('due_at'), row.get('appointment_at')
    if row.get('overdue') and due:
        hours = int((now - due).total_seconds() // 3600)
        return 'Trễ %d giờ' % max(hours, 1) if hours < 24 else 'Trễ %d ngày' % (hours // 24)
    if appt and key != 'service_appointment_overdue':
        local = appt.astimezone(now.tzinfo)
        return 'Hẹn ' + local.strftime('%H:%M' if local.date() == now.date() else '%d/%m %H:%M')
    if row.get('overdue') and key not in WHY:return 'Quá hạn'
    return WHY.get(key, 'Quá hạn')


# TUẤN 30/11/2026: một đơn bán vừa chờ thợ nhận vừa chờ kho giao hiện MỘT dòng ở Làm ngay,
# ghi đủ các bước còn chờ, mỗi bước một nút; số tiền chỉ hiện một lần.
ORDER_KINDS = ('order', 'delivery')


def _merge_orders(hot):
    out, seen, merged = [], {}, 0
    for row in hot:
        if row.get('kind') not in ORDER_KINDS:
            out.append(row)
            continue
        first = seen.get(row['id'])
        if first is None:
            row = dict(row, steps=[dict(key=row['group_key'], title=row['group_title'], area=row['area'], area_name=row['area_name'], verb=row['verb'], link=row['link'])])
            seen[row['id']] = row
            out.append(row)
            continue
        merged += 1
        first['red'] = first['red'] or row['red']
        if not any(st['link'] == row['link'] and st['verb'] == row['verb'] for st in first['steps']):
            first['steps'].append(dict(key=row['group_key'], title=row['group_title'], area=row['area'], area_name=row['area_name'], verb=row['verb'], link=row['link']))
    for row in out:
        if len(row.get('steps') or ()) < 2:
            row.pop('steps', None)
    return out, merged


def page(request: Request, user, session):
    key = request.query_params.get('nhom', '')
    try:
        number = int(request.query_params.get('trang', '1'))
        if number < 1:raise ValueError
    except ValueError:
        raise BusinessError('BAD_PAGE', 'Số trang chưa hợp lệ.')
    groups = [my_work.filtered(session, user, key, number)] if key else my_work.collect(session, user)
    # Việc đang chờ luôn ở đầu; không bắt người dùng lướt qua các nhóm rỗng.
    groups.sort(key=lambda group: (group['count'] == 0, not any(row.get('overdue') for row in group['rows'])))
    icons = {g['key']: nav.NAV_ICONS[next((label for part, label in ICON_BY if part in g['key']), 'Kho')] for g in groups}
    area_key = request.query_params.get('khu', '')
    view = request.query_params.get('xem', '')
    if area_key == 'late':area_key, view = '', 'now'
    known = {_area(user, g['key']) for g in groups}
    if area_key not in known:area_key = ''
    if view not in BANDS:view = ''
    busy = [g for g in groups if g['count']]
    total = sum(g['count'] for g in busy)
    shown = [g for g in busy if not area_key or _area(user, g['key']) == area_key]
    kho = []
    if 'warehouse' in user.roles:
        by_key = {g['key']: g for g in shown}
        kho = [dict(title=t, sub=sub, groups=[by_key[k] for k in keys if k in by_key]) for t, sub, keys in KHO_STEPS]
        kho = [step for step in kho if step['groups']]
        shown = [g for g in shown if g['key'] not in KHO_KEYS]
    kho_n = sum(g['count'] for step in kho for g in step['groups'])
    clock = my_work._now()
    hot = []
    for g in shown:
        urgent = g['key'] in URGENT
        for row in g['rows']:
            if urgent or (row.get('overdue') and g['key'] not in CALM):
                red = bool(row.get('overdue')) or g['key'] == 'service_appointment_overdue'
                hot.append(dict(row, group_key=g['key'], group_title=g['title'], verb=row.get('next_label') or VERBS.get(g['key'], 'Mở'),
                    when=_when(row, g['key'], clock), red=red, area=_area(user, g['key']), area_name=AREA_NAMES[_area(user, g['key'])]))
    order = {k: i for i, k in enumerate(URGENT)}
    hot.sort(key=lambda r: (not r['red'], order.get(r['group_key'], -1), r.get('appointment_at') or r.get('due_at') or clock))
    hot, merged = _merge_orders(hot)
    # Nhóm gấp có nhiều hơn số dòng đang hiện thì có link Xem tất cả.
    shown_hot = hot[:NOW_SHOWN]
    now_more = [g for g in shown if g['key'] in URGENT and g['count'] > sum(1 for r in shown_hot if g['key'] in [r['group_key']] + [st['key'] for st in r.get('steps', ())])]
    total -= merged
    late_left = lambda g: 0 if g['key'] in CALM else sum(1 for r in g['rows'] if r.get('overdue'))
    day = [g for g in shown if _band(g['key']) == 'day' and g['count'] > late_left(g) and g['key'] not in CALM]
    # TUẤN 2026-10-27: nhóm mua hàng gập thành một dòng như phần tiền, nằm dưới Trong ngày.
    buy = [g for g in shown if g['key'] in CALM and g['count']]
    money = [g for g in shown if _band(g['key']) == 'money' and g['count'] > late_left(g)]
    counts = dict(now=sum(g['count'] for g in shown if g['key'] in URGENT) + sum(late_left(g) for g in shown if g['key'] not in URGENT) - merged,
        day=sum(g['count'] - late_left(g) for g in day), buy=sum(g['count'] for g in buy), money=sum(g['count'] - late_left(g) for g in money), kho=kho_n)
    link = lambda xem, khu: '/viec-cua-toi' + ('?' + urlencode({k: v for k, v in (('xem', xem), ('khu', khu)) if v}) if xem or khu else '')
    tiles = [dict(label=label, n=counts[band], sub=sub, href=link('' if view == band else band, area_key),
        on=view == band, tone='hot' if band == 'now' and counts['now'] else band)
        for band, label, sub in (('now', 'Làm ngay', 'Quá hạn, có hẹn, khách chờ'), ('day', 'Trong ngày', 'Cần làm, chưa trễ'),
            ('money', 'Tiền · làm sau', 'Báo thu, xác nhận, trả NCC')) + ((('kho', 'Việc kho', 'Giao, cấp, nhận hàng'),) if kho else ())]
    chips = [dict(label='Tất cả', href=link(view, ''), on=not area_key, key='')] + [
        dict(label=name, href=link(view, code), on=area_key == code, key=code)
        for code, name, _ in AREAS if code in known]
    money_open = view == 'money' or not (counts['now'] or counts['day'])
    shortcuts = [(label, href) for label, href, roles in (
        ('Tạo báo giá','/bao-gia/moi',quotes.WRITERS),
        ('Nhận đơn dịch vụ' if nav.allowed(user,'/dich-vu') else 'Nhận đơn mực','/dich-vu/moi',service_tickets.CREATORS),
        ('Lập đơn mua','/don-mua/moi',('warehouse',))) if has_role(user,*roles) and nav.allowed(user,href)]
    from .. import truong_nhom
    ai_note = None if key else truong_nhom.note_for(session, user)
    asked = [] if key else sorted((t for t in truong_nhom.open_tasks(session, user.id) if t.item_key == truong_nhom.GD_NHAC),
                                  key=lambda t: (t.due_at is None, t.due_at, t.id))
    return render(request, 'viec_cua_toi.jinja', kho=kho, ai_note=ai_note, asked=asked, when=truong_nhom.when, now_at=truong_nhom._now(), groups=groups, hot=shown_hot, now_more=now_more, day=day, buy=buy, money=money, counts=counts, view=view,
        chips=chips, money_open=money_open, calm=CALM, tiles=tiles, area_key=area_key, total=total, labels=LABELS, verbs=VERBS, icons=icons, hints=HINTS, shortcuts=shortcuts,
        advance_pending=payroll.pending_count(session,user),attendance_pending=attendance.pending_count(session,user) if has_role(user,'director','finance') else 0,disposal_pending=_disposal_pending(session,user),pending_notices=alerts.pending_notices(session,user),selected_group=key, page=number,
        watch=None if key else dict(url='/viec-cua-toi/moi', stamp=work_watch.my_queue(session, user, groups)), notice=NOTICES.get(request.query_params.get('xong', ''), ''))
