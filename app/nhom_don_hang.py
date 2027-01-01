"""Tin nhóm Zalo chung (nhóm chat giao việc): chào ngày mới 07:30 + mọi việc đơn hàng/dịch vụ, đánh số thứ tự theo ngày.

TUẤN 28/12/2026: "mỗi 7h30 sáng nhắn 1 tin chào ngày mới dd/mm/yyyy + slogan tạo tinh thần làm việc cho ngày mới. Đơn hàng
hoặc dịch vụ chốt nhắn lên + đánh số thứ tự ở đầu theo ngày." Trả lời 5 câu kế hoạch: không hiện tổng tiền (chỉ "Thu khi
giao" cho đơn thợ giao), hiện đầy đủ SĐT + địa chỉ, ngoài giờ gom lại gửi sau tin chào 07:30, nhóm chat giao việc, làm cả 5 loại
tin (đơn bán chốt, phiếu dịch vụ mới, giao thợ/thợ nhận, xong, hủy).

- TUẤN 28/12 00:38: chỉ đánh số đơn bán chốt + phiếu dịch vụ mới (tin giao thợ/xong/hủy không số). Sáng sau tin chào lên
  danh sách đánh số trước: việc hẹn hôm nay, rồi việc chưa xong từ hôm trước. Việc hẹn ngày sau chưa lên, sáng ngày hẹn mới lên.
- Giám đốc tích nhóm ở Trợ lý Zalo > Đã gắn (zalo_chats.order_feed). Chưa tích nhóm nào thì không ghi, không gửi gì.
- Chạy trong vòng mỗi phút của dispatch_alerts (đã giữ khóa, một máy chạy). Mỗi việc một dòng zalo_group_feed (khóa duy nhất)
  nên không gửi trùng. Thấy việc trong WINDOW gần đây thì ghi dòng chờ; trong giờ làm việc thì gửi theo thứ tự, số thứ tự lấy
  theo ngày GỬI (tin gom ngoài giờ đánh số tiếp sau tin chào). Nội dung soạn lúc gửi theo tình trạng mới nhất; việc đã hủy trước
  khi kịp báo thì bỏ, tin hủy chỉ gửi khi trước đó nhóm đã được báo việc đó.
- TUẤN 28/12 (hỏi "đơn sản xuất có chưa?"): thêm phiếu sản xuất: lập phiếu mới báo 1 tin, hoàn thành báo 1 tin (số tốt/hỏng).
  Không đánh số, không lên danh sách sáng (việc nội bộ kho, không có khách/hẹn).
- TUẤN 28/12 08:51: đơn bán chỉ lên nhóm khi cần thợ (Thợ giao, kể cả thợ giao tới nhà xe); tại quầy, khách lấy sau, vận chuyển không lên.
- Zalo lỗi thì lỗi hiện ở Tin nhắn Zalo, đơn/phiếu không bị ảnh hưởng. Bỏ khách dữ liệu thử (is_test). Không bao giờ ghi tiền/kho.
"""
import logging
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import audit
from .config import get_settings
from .errors import BusinessError
from .models import (AttendanceHoliday, Customer, CustomerPhone, CustomerSite, ProductionOrder, SalesOrder, SalesOrderLine,
                     ServiceStep, ServiceTicket, User, ZaloChat, ZaloGroupFeed)
from .security import has_role
from .service_sla import TZ

log = logging.getLogger(__name__)

GREET_FROM = time(7, 30)
GREET_UNTIL = time(10, 0)  # máy chủ khởi động lại muộn vẫn gửi bù tới 10:00, sau đó bỏ
WORK_UNTIL = time(18, 0)  # sau giờ này (và ngày nghỉ) gom lại, gửi sau tin chào sáng ngày làm việc kế
WINDOW = timedelta(minutes=60)  # chỉ nhặt việc mới trong khoảng này: lần bật đầu tiên không dội tin cũ
BATCH = 30
DAYS = ('Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy', 'Chủ nhật')
FULFILL = {'TAI_QUAY': 'Lấy tại quầy', 'KHACH_LAY_SAU': 'Khách lấy sau', 'THO_GIAO': 'Thợ giao', 'VAN_CHUYEN': 'Gửi vận chuyển'}
KIND = {'SUA_TAI_CHO': 'Sửa tại chỗ', 'MANG_VE': 'Mang máy về xưởng', 'BAO_HANH': 'Bảo hành', 'MUC_DINH_KY': 'Mực định kỳ'}
PRIORITY = {'KHAN': 'KHẨN', 'GAP': 'GẤP'}
STATUS = {'MOI': 'Chưa giao thợ', 'DA_GIAO': 'Đã giao thợ', 'DA_NHAN': 'Thợ đã nhận', 'DA_HEN': 'Đã hẹn khách', 'DANG_LAM': 'Đang làm',
          'CHO_LINH_KIEN': 'Chờ linh kiện', 'TAM_DUNG': 'Tạm dừng'}
OPEN_TICKET = tuple(STATUS)
OPEN_ORDER = ('DA_CHOT', 'GIAO_MOT_PHAN')
TECH_ORDER = ('THO_GIAO',)  # TUẤN 28/12 08:51: tại quầy / khách tới lấy / vận chuyển không lên nhóm, chỉ việc cần thợ
# TUẤN 09:53: gửi nhà xe = Thợ giao tới nhà xe (Giao tới: địa chỉ nhà xe); tin kèm dòng Ghi chú của đơn (tên nhà xe, giờ xe)
SLOGANS = (
    'Khách hàng hài lòng là thước đo của mọi công việc.',
    'Làm đúng ngay từ đầu, khách yên tâm, mình nhẹ việc.',
    'Một máy in chạy tốt là một văn phòng làm việc trơn tru.',
    'Nhanh mà chắc, gọn mà kỹ, đó là chất Thành Đức.',
    'Mỗi cuộc gọi là một cơ hội giúp khách và giữ khách.',
    'Đúng hẹn là lời hứa, giữ hẹn là uy tín.',
    'Việc hôm nay xong hôm nay, ngày mai nhẹ nhàng hơn.',
    'Cùng nhau làm, cùng nhau tiến, cùng nhau hưởng thành quả.',
    'Chăm chút từng chi tiết nhỏ để khách nhớ đến mình.',
    'Hỏi kỹ một câu, đỡ sai một lần.',
    'Ghi đủ trên app, cả đội cùng thấy, không ai phải hỏi lại.',
    'Thái độ tốt mở cửa, tay nghề tốt giữ khách.',
    'Mỗi ngày tốt hơn hôm qua một chút là đủ.',
    'Khách gọi là có, việc giao là xong.',
    'Sạch sẽ, gọn gàng, chuyên nghiệp từ chiếc máy đến lời chào.',
    'Tận tâm với khách như làm cho chính mình.',
    'Nói được làm được, làm xong báo ngay.',
    'Cẩn thận với hàng hóa, rõ ràng với tiền bạc.',
    'Một nụ cười, một lời cảm ơn, khách sẽ quay lại.',
    'Sửa máy bằng tay nghề, giữ khách bằng cái tâm.',
    'Chia sẻ khó khăn sớm, cả đội cùng gỡ nhanh.',
    'Tốc độ phục vụ là lợi thế cạnh tranh của mình.',
    'Học thêm một điều mới mỗi ngày, tay nghề vững mỗi năm.',
    'Không để khách phải chờ lâu, không để việc phải nhắc nhiều.',
    'Giữ lời với khách, giữ kỷ luật với mình.',
    'Đơn nhỏ cũng phục vụ chu đáo như đơn lớn.',
    'Mỗi người làm tốt phần mình, cả công ty mạnh lên.',
    'Bắt đầu ngày mới với năng lượng tích cực và mục tiêu rõ ràng.',
    'Chất lượng hôm nay là đơn hàng ngày mai.',
    'Cùng Thành Đức, mỗi ngày là một ngày làm việc ý nghĩa.',
)


def _now() -> datetime:
    from . import dashboard
    return dashboard._now()


def _local(value: datetime) -> datetime:
    return value.astimezone(TZ)


def _ddmm(d) -> str:
    return d.strftime('%d/%m')


def _money(value: int) -> str:
    return f'{value:,}'.replace(',', '.') + ' đ'


def is_workday(session, day: date) -> bool:
    return day.weekday() in get_settings().work_days and session.get(AttendanceHoliday, day) is None


def working(session, now: datetime) -> bool:
    local = _local(now)
    return GREET_FROM <= local.time() < WORK_UNTIL and is_workday(session, local.date())


def slogan(day: date) -> str:
    return SLOGANS[day.toordinal() % len(SLOGANS)]


def greeting(day: date) -> str:
    return '\n'.join((f'☀️ CHÀO NGÀY MỚI · {DAYS[day.weekday()]} {day.strftime("%d/%m/%Y")}', '',
                      f'“{slogan(day)}”', '', 'Chúc cả nhà một ngày làm việc vui vẻ và hiệu quả! 💪'))


def groups(session) -> list[ZaloChat]:
    return list(session.scalars(select(ZaloChat).where(ZaloChat.chat_type == 'GROUP').order_by(ZaloChat.display_name, ZaloChat.id)))


def targets(session) -> list[ZaloChat]:
    return list(session.scalars(select(ZaloChat).where(ZaloChat.chat_type == 'GROUP', ZaloChat.order_feed.is_(True))
                                .order_by(ZaloChat.id)))


def set_groups(session, user: User, chat_ids) -> None:
    """Giám đốc chọn nhóm Zalo chung nhận tin chào sáng + đơn hàng/dịch vụ."""
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc chọn nhóm nhận tin đơn hàng.', status=403)
    wanted = {int(x) for x in chat_ids if str(x).isascii() and str(x).isdigit() and len(str(x)) < 10}
    for chat in groups(session):
        on = chat.id in wanted
        if chat.order_feed != on:
            audit.record(session, user, 'nhom_don_hang.group', 'zalo_chat', str(chat.id), dict(on=chat.order_feed), dict(on=on))
            chat.order_feed = on
    session.commit()


# ---------- soạn tin ----------

def _short_name(session, user_id) -> str:
    u = session.get(User, user_id) if user_id else None
    return (u.full_name or u.username).split()[-1] if u is not None else ''


def _qty(value) -> str:
    return str(int(value)) if value == int(value) else str(value).rstrip('0').rstrip('.')


def _main_phone(session, code: str) -> str:
    rows = list(session.scalars(select(CustomerPhone).where(CustomerPhone.customer_code == code)
                                .order_by(CustomerPhone.is_contact, CustomerPhone.phone)))
    return rows[0].phone if rows else ''


def _customer(session, code: str) -> Customer | None:
    return session.get(Customer, code)


def _contact_lines(name: str, phone: str, address: str) -> list[str]:
    out = []
    who = ' · '.join(x for x in (name.strip(), phone.strip()) if x)
    if who:
        out.append(f'Liên hệ: {who}')
    address = ' '.join((address or '').split())
    if address:
        out.append(f'Địa chỉ: {address[:160]}')
    return out


def _cust_name(c, code) -> str:
    return c.name if c else code  # TUẤN 29/12: tin gọn hơn, bỏ mã KTD


def order_text(session, o: SalesOrder, seq: int, label: str = '🛒 ĐƠN BÁN CHỐT') -> str:
    from .dispatch_alerts import base_url
    c = _customer(session, o.customer_code)
    lines = [f'#{seq} · {label} · {o.number}', f'Khách: {_cust_name(c, o.customer_code)}']
    items = list(session.scalars(select(SalesOrderLine).where(SalesOrderLine.order_id == o.id).order_by(SalesOrderLine.line_no)))
    if label != '🛒 ĐƠN BÁN CHỐT':  # tin sáng (TUẤN 28/12: gọn hơn): một dòng
        if items:
            lines.append(_one_line('Hàng', [(line.qty, line.description) for line in items]))
    else:
        for i, line in enumerate(items[:3]):
            lines.append(f"{'Hàng: ' if i == 0 else '      '}{_qty(line.qty)} × {line.description[:60]}")
        if len(items) > 3:
            lines.append(f'      và {len(items) - 3} dòng khác')
    giao = FULFILL.get(o.fulfillment, o.fulfillment)
    if o.promised_date:
        giao += f' · hẹn {_ddmm(o.promised_date)}'
    tho = _short_name(session, o.delivery_assignee_id)
    if tho:
        giao += f' · thợ {tho}'
    lines.append(f'Giao: {giao}')
    ships = o.fulfillment in ('THO_GIAO', 'VAN_CHUYEN')
    site = o.delivery_site
    address = (o.delivery_address or (site.address if site else '') or (c.address if c else '')) if ships else ''
    lines += _contact_lines(o.contact_name or (site.contact_name if site else ''),
                            o.recipient_phone or (site.contact_phone if site else '') or _main_phone(session, o.customer_code), address)
    if o.fulfillment == 'THO_GIAO' and o.payment_term in ('TRA_NGAY', 'DAT_COC'):
        due = (o.total or 0) - (o.deposit_amount or 0)
        if due > 0:
            lines.append(f'Thu khi giao: {_money(due)}')
    note = ' '.join((o.note or '').split())
    if note and not note.startswith('Đơn nháp từ Zalo'):
        lines.append(f'Ghi chú: {note[:120]}')  # tên nhà xe, giờ xe chạy
    seller = _short_name(session, o.confirmed_by or o.created_by)
    if seller:
        lines.append(f'Người chốt: {seller}')
    lines.append(f'Xem: {base_url()}/don-ban/{o.id}')
    return '\n'.join(lines)


def kind_label(t: ServiceTicket) -> str:
    """Khách mang máy tới quầy (counter_intake) lưu kind MANG_VE nhưng ghi đúng là khách mang tới (TUẤN 28/12)."""
    if t.counter_intake:
        return 'Khách mang máy tới'
    return KIND.get(t.kind, '')  # loại chưa chọn (điều phối/thợ chọn sau): không ghi chữ "Dịch vụ" chung chung


def _ticket_contact(session, t: ServiceTicket, c) -> list[str]:
    site = session.get(CustomerSite, t.site_id) if t.site_id else None
    return _contact_lines(site.contact_name if site else '', (site.contact_phone if site else '') or _main_phone(session, t.customer_code),
                          (site.address if site else '') or (c.address if c else ''))


def _one_line(head: str, rows) -> str:
    """'Hàng: 1 × Mực in Epson 057 BK… + 11 mã khác (tổng 12)'."""
    qty, name = rows[0]
    name = ' '.join(str(name).split())
    text = f'{head}: {_qty(qty)} × {name[:40]}' + ('…' if len(name) > 40 else '')
    if len(rows) > 1:
        total = sum(q for q, _ in rows)
        text += f' + {len(rows) - 1} mã khác (tổng {_qty(total)})'
    return text


def _machine_lines(session, t: ServiceTicket, compact: bool = False) -> list[str]:
    """Máy (model + serial) và mực điều phối chọn sẵn cho phiếu Mực định kỳ (TUẤN 28/12 hỏi mẫu tin nạp mực)."""
    from .models import Equipment, PartRequest, Product
    from .part_requests import INK_REASON
    out = []
    eq = session.get(Equipment, t.serial) if t.serial else None
    if eq is not None:
        p = session.get(Product, eq.product_code) if eq.product_code else None
        out.append(f"Máy: {(p.name if p else eq.model_name) or ''} · SN {t.serial}".replace(': ·', ':'))
    if t.kind == 'MUC_DINH_KY':
        reqs = list(session.scalars(select(PartRequest).where(PartRequest.ticket_id == t.id, PartRequest.reason == INK_REASON,
                                                              PartRequest.status != 'DA_HUY').order_by(PartRequest.id)))
        if compact and reqs:
            names = {r.product_code: getattr(session.get(Product, r.product_code), 'name', r.product_code) for r in reqs}
            out.append(_one_line('Mực', [(r.qty, names[r.product_code]) for r in reqs]))
            return out
        for i, r in enumerate(reqs[:4]):
            p = session.get(Product, r.product_code)
            out.append(f"{'Mực: ' if i == 0 else '     '}{_qty(r.qty)} × {(p.name if p else r.product_code)[:60]}")
        if len(reqs) > 4:
            out.append(f'     và {len(reqs) - 4} mã khác')
    return out


def ticket_text(session, t: ServiceTicket, seq: int, label: str = '🛠 PHIẾU DỊCH VỤ MỚI') -> str:
    from .dispatch_alerts import base_url
    c = _customer(session, t.customer_code)
    head = kind_label(t)
    if t.tech_created:
        head += f' · {_short_name(session, t.created_by) or "Thợ"} tự lên phiếu'
    if t.priority in PRIORITY:
        head += f' · Ưu tiên {PRIORITY[t.priority]}'
    if label != '🛠 PHIẾU DỊCH VỤ MỚI' and t.status in STATUS:
        head += f' · {STATUS[t.status]}'
    lines = [f'#{seq} · {label} · {t.number}'] + ([head.lstrip(' ·')] if head.strip(' ·') else [])
    lines.append(f'Khách: {_cust_name(c, t.customer_code)}')
    lines += _ticket_contact(session, t, c)
    lines += _machine_lines(session, t, compact=label != '🛠 PHIẾU DỊCH VỤ MỚI')
    symptom = ' '.join((t.symptom or '').split())
    if symptom:
        lines.append(f"{'Yêu cầu' if t.kind == 'MUC_DINH_KY' else 'Lỗi'}: {symptom[:120]}")
    who = _short_name(session, t.assignee_id)
    last = [f"Hẹn {_local(t.appointment_at).strftime('%H:%M %d/%m')}"] if t.appointment_at else []
    lines.append(' · '.join(last + [f'Thợ: {who}' if who else 'Chưa giao thợ']))  # TUẤN 29/12: gọn, hẹn + thợ một dòng
    lines.append(f'Xem: {base_url()}/dich-vu/{t.id}')
    return '\n'.join(lines)


def _ref(session, typ: str, ident: int):
    return session.get({'don': SalesOrder, 'sx': ProductionOrder}.get(typ, ServiceTicket), ident)


def _link(typ: str, ident) -> str:
    from .dispatch_alerts import base_url
    return f"{base_url()}/{dict(don='don-ban', sx='san-xuat').get(typ, 'dich-vu')}/{ident}"


def production_text(session, p: ProductionOrder, done: bool = False) -> str:
    """Phiếu sản xuất (không số): lập mới / hoàn thành. Không ghi giá vốn."""
    from .models import Product
    from .production import KINDS
    rows = [(o.qty_plan, o.product_code) for o in p.outputs] or [(p.qty_plan, p.product_code)]
    rows = [(q, getattr(session.get(Product, code), 'name', code)) for q, code in rows]
    head = f'✅ SẢN XUẤT XONG · {p.number}' if done else f'🏭 PHIẾU SẢN XUẤT MỚI · {p.number}'
    lines = [head, f'Loại: {KINDS.get(p.kind, p.kind)}', _one_line('Hàng', rows)]
    who = _short_name(session, p.technician_id)
    if done:
        lines.append(f'Kết quả: {p.qty_good} tốt' + (f' · {p.qty_scrap} hỏng' if p.qty_scrap else ''))
        lines.append(f'Thợ: {who or "?"}')
    else:
        lines.append(f'Thợ: {who}' if who else 'Thợ: Chưa giao thợ')
        note = ' '.join((p.note or '').split())
        if note:
            lines.append(f'Ghi chú: {note[:120]}')
    lines.append(f'Xem: {_link("sx", p.number)}')
    return '\n'.join(lines)


def follow_text(session, kind: str, typ: str, obj, who_id: int | None) -> str:
    """Tin theo dõi (giao thợ, xong, hủy): TUẤN 28/12 chỉ đánh số đơn bán chốt + phiếu mới, tin này không đánh số."""
    c = _customer(session, obj.customer_code)
    name = 'Đơn bán' if typ == 'don' else kind_label(obj)
    who = _short_name(session, who_id)
    if kind == 'GIAO_THO':
        head = f'👷 GIAO THỢ · {obj.number} → {who or "?"}'
    elif kind == 'XONG':
        head = f"✅ {'ĐÃ GIAO XONG' if typ == 'don' else 'HOÀN THÀNH'} · {obj.number}"
    else:
        head = f'❌ ĐÃ HỦY · {obj.number}'
    second = ([name] if name else []) + [_cust_name(c, obj.customer_code)]
    if kind == 'GIAO_THO' and typ == 'dv' and obj.appointment_at:  # TUẤN 29/12: giao thợ gọn, địa chỉ/SĐT đã có ở tin phiếu mới
        second.append(f"hẹn {_local(obj.appointment_at).strftime('%H:%M %d/%m')}")
    lines = [head, ' · '.join(second)]
    if kind == 'XONG' and who:
        lines.append(f"{'Người giao' if typ == 'don' else 'Thợ'}: {who}")
    if kind == 'HUY':
        reason = ' '.join(((obj.cancel_reason if typ == 'don' else obj.status_reason) or '').split())
        if reason:
            lines.append(f'Lý do: {reason[:120]}')
    lines.append(f'Xem: {_link(typ, obj.id)}')
    return '\n'.join(lines)


# ---------- tìm việc mới ----------

def _not_test(model):
    q = select(model).join(Customer, Customer.code == model.customer_code).where(Customer.is_test.is_not(True))
    return q.where(SalesOrder.fulfillment.in_(TECH_ORDER)) if model is SalesOrder else q


def _events(session, now: datetime) -> list[tuple[datetime, str, str, int | None]]:
    """(lúc, khóa, loại, ref_id). Khóa: don:<id>, dv:<id>, giao:don|dv:<id>:<thợ>, xong:don|dv:<id>, huy:don|dv:<id>."""
    since = now - WINDOW
    out = []
    for o in session.scalars(_not_test(SalesOrder).where(SalesOrder.confirmed_at >= since,
                                                          SalesOrder.status.in_(('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO')))):
        out.append((o.confirmed_at, f'don:{o.id}', 'DON_BAN', o.id))
    for o in session.scalars(_not_test(SalesOrder).where(SalesOrder.delivery_assigned_at >= since,
                                                          SalesOrder.delivery_assignee_id.is_not(None))):
        out.append((o.delivery_assigned_at, f'giao:don:{o.id}:{o.delivery_assignee_id}', 'GIAO_THO', o.id))
    for o in session.scalars(_not_test(SalesOrder).where(SalesOrder.delivered_at >= since, SalesOrder.status == 'DA_GIAO',
                                                          SalesOrder.fulfillment != 'TAI_QUAY')):
        out.append((o.delivered_at, f'xong:don:{o.id}', 'XONG', o.id))
    for o in session.scalars(_not_test(SalesOrder).where(SalesOrder.updated_at >= since, SalesOrder.status == 'DA_HUY')):
        out.append((o.updated_at, f'huy:don:{o.id}', 'HUY', o.id))
    for t in session.scalars(_not_test(ServiceTicket).where(ServiceTicket.created_at >= since, ServiceTicket.split_from_id.is_(None))):
        out.append((t.created_at, f'dv:{t.id}', 'DICH_VU', t.id))
    steps = session.scalars(select(ServiceStep).join(ServiceTicket, ServiceTicket.id == ServiceStep.ticket_id)
                            .join(Customer, Customer.code == ServiceTicket.customer_code)
                            .where(ServiceStep.at >= since, Customer.is_test.is_not(True)).order_by(ServiceStep.id))
    for st in steps:
        if st.assignee_id is not None:
            prev = session.scalar(select(ServiceStep.assignee_id).where(ServiceStep.ticket_id == st.ticket_id, ServiceStep.id < st.id)
                                  .order_by(ServiceStep.id.desc()).limit(1))
            if prev != st.assignee_id:
                out.append((st.at, f'giao:dv:{st.ticket_id}:{st.assignee_id}', 'GIAO_THO', st.id))
        if st.to_status in ('HOAN_THANH', 'DA_HUY') and st.from_status != st.to_status:
            kind = 'XONG' if st.to_status == 'HOAN_THANH' else 'HUY'
            out.append((st.at, f"{'xong' if kind == 'XONG' else 'huy'}:dv:{st.ticket_id}", kind, st.id))
    for p in session.scalars(select(ProductionOrder).where(ProductionOrder.created_at >= since)):
        out.append((p.created_at, f'sx:{p.id}', 'SAN_XUAT', p.id))
    for p in session.scalars(select(ProductionOrder).where(ProductionOrder.finished_at >= since,
                                                           ProductionOrder.status.in_(('HOAN_THANH', 'DA_NHAP')))):
        out.append((p.finished_at, f'xong:sx:{p.id}', 'XONG', p.id))
    return sorted(out, key=lambda e: e[0])


def _claim(session, key: str, kind: str, day: date, ref_id: int | None) -> ZaloGroupFeed | None:
    if session.scalar(select(ZaloGroupFeed.id).where(ZaloGroupFeed.key == key)) is not None:
        return None
    row = ZaloGroupFeed(key=key, kind=kind, day=day, ref_id=ref_id)
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    return row


def _when(obj) -> date | None:
    """Ngày hẹn: đơn bán = ngày hẹn giao, phiếu dịch vụ = ngày hẹn khách."""
    if isinstance(obj, SalesOrder):
        return obj.promised_date
    return _local(obj.appointment_at).date() if obj.appointment_at else None


def morning_list(session, today: date) -> list[tuple[str, object, str]]:
    """Đầu ngày (TUẤN 28/12): ưu tiên việc hẹn hôm nay, rồi việc chưa xong từ hôm trước. Việc hẹn ngày sau chưa lên.
    Trả (typ, đối tượng, nhãn) theo thứ tự đánh số."""
    start = datetime.combine(today, time(0, 0), TZ)
    orders = list(session.scalars(_not_test(SalesOrder).where(SalesOrder.status.in_(OPEN_ORDER)).order_by(SalesOrder.confirmed_at, SalesOrder.id)))
    tickets = list(session.scalars(_not_test(ServiceTicket).where(ServiceTicket.status.in_(OPEN_TICKET))
                                   .order_by(ServiceTicket.created_at, ServiceTicket.id)))
    hen, cu = [], []
    for o in orders:
        when = o.promised_date
        if when == today:
            hen.append((datetime.combine(today, time(0, 0), TZ), 'don', o))
        elif (when is None or when < today) and o.confirmed_at is not None and o.confirmed_at < start:
            cu.append((o.confirmed_at, 'don', o))
    for t in tickets:
        when = _when(t)
        if when == today:
            hen.append((t.appointment_at, 'dv', t))
        elif (when is None or when < today) and t.created_at < start:
            cu.append((t.created_at, 'dv', t))
    out = [(typ, obj, '📅 HẸN HÔM NAY') for _, typ, obj in sorted(hen, key=lambda e: (e[0], e[1], e[2].id))]
    for at, typ, obj in sorted(cu, key=lambda e: (e[0], e[1], e[2].id)):
        out.append((typ, obj, f'⏳ CHƯA XONG TỪ {_ddmm(_local(at))}'))
    return out


def _morning(session, today: date, now: datetime, chats, send) -> int:
    count = 0
    for typ, obj, label in morning_list(session, today):
        row = _claim(session, f'sang:{today.isoformat()}:{typ}:{obj.id}', 'SANG', today, obj.id)
        if row is None:
            continue
        seq = (session.scalar(select(func.max(ZaloGroupFeed.seq)).where(ZaloGroupFeed.day == today)) or 0) + 1
        row.seq = seq
        body = order_text(session, obj, seq, label) if typ == 'don' else ticket_text(session, obj, seq, label)
        _send(session, row, body, chats, send, now)
        count += 1
        first = session.scalar(select(ZaloGroupFeed).where(ZaloGroupFeed.key == f'{typ}:{obj.id}', ZaloGroupFeed.sent_at.is_(None)))
        if first is not None:  # tin "mới" gom từ tối qua đã nằm trong danh sách sáng: bỏ, không lên 2 lần
            first.sent_at = now
            session.commit()
    return count


def _announced(session, typ: str, ident: int) -> ZaloGroupFeed | None:
    """Dòng tin đầu (đơn chốt / phiếu mới) đã gửi có số thứ tự."""
    return session.scalar(select(ZaloGroupFeed).where(ZaloGroupFeed.key == f'{typ}:{ident}', ZaloGroupFeed.seq.is_not(None)))


def _body(session, row: ZaloGroupFeed, seq: int, today: date) -> str | None:
    """Soạn tin lúc gửi theo tình trạng mới nhất; None = bỏ (đã hủy trước khi báo, tin hủy của việc chưa từng báo...)."""
    parts = row.key.split(':')
    if row.kind == 'SAN_XUAT' or (row.kind == 'XONG' and parts[1] == 'sx'):
        p = session.get(ProductionOrder, int(parts[-1]))
        if p is None or p.status == 'DA_HUY':
            return None
        return production_text(session, p, done=row.kind == 'XONG')
    if row.kind in ('DON_BAN', 'DICH_VU'):
        typ, ident = parts[0], int(parts[1])
        obj = _ref(session, typ, ident)
        if obj is None or obj.status == 'DA_HUY':
            return None
        when = _when(obj)
        if when is not None and when > today:
            return None  # hẹn ngày sau: sáng ngày hẹn mới lên, trong danh sách Hẹn hôm nay
        return order_text(session, obj, seq) if typ == 'don' else ticket_text(session, obj, seq)
    typ, ident = parts[1], int(parts[2])
    obj = _ref(session, typ, ident)
    if obj is None:
        return None
    first = session.scalar(select(ZaloGroupFeed).where(ZaloGroupFeed.key == f'{typ}:{ident}'))
    if row.kind == 'HUY':
        return follow_text(session, 'HUY', typ, obj, None) if _announced(session, typ, ident) else None
    if obj.status == 'DA_HUY':
        return None
    if row.kind == 'GIAO_THO':
        who = int(parts[3])
        if typ == 'don':
            at, current = obj.delivery_assigned_at, obj.delivery_assignee_id
        else:
            step = session.get(ServiceStep, row.ref_id)
            at, current = (step.at if step else None), obj.assignee_id
        if current != who:  # đã đổi thợ khác trước khi kịp báo: tin của thợ mới sẽ báo
            return None
        if first is not None and (first.sent_at is None or (at is not None and first.sent_at >= at)):
            return None  # tin đơn/phiếu mới đã (hoặc sẽ) ghi tên thợ này
        return follow_text(session, 'GIAO_THO', typ, obj, who)
    who = obj.delivered_by if typ == 'don' else (obj.repaired_by or obj.assignee_id)
    return follow_text(session, 'XONG', typ, obj, who)


def _send(session, row: ZaloGroupFeed, body: str, chats, send, now) -> None:
    for chat in chats:
        msg = send(session, chat, body, None, 'thong_bao', hold=False)
        if row.message_id is None and getattr(msg, 'id', None):
            row.message_id = msg.id
    row.sent_at = now
    session.commit()


def run_once(session, now=None, sender=None) -> int:
    s = get_settings()
    if not s.group_feed or not s.zalo_bot_token.strip():
        return 0
    chats = targets(session)
    if not chats:
        return 0
    from . import zalo_bot
    send = sender if sender is not None else zalo_bot.send_text
    now = now or _now()
    today = _local(now).date()
    count = 0
    if GREET_FROM <= _local(now).time() < GREET_UNTIL and is_workday(session, today):
        row = _claim(session, f'chao:{today.isoformat()}', 'CHAO', today, None)
        if row is not None:
            _send(session, row, greeting(today), chats, send, now)
            count += 1
            count += _morning(session, today, now, chats, send)
    for at, key, kind, ref_id in _events(session, now):
        _claim(session, key, kind, _local(at).date(), ref_id)
    if not working(session, now):
        return count  # ngoài giờ: đã ghi chờ, sáng mai gửi sau tin chào
    pending = list(session.scalars(select(ZaloGroupFeed).where(ZaloGroupFeed.sent_at.is_(None), ZaloGroupFeed.kind != 'CHAO')
                                   .order_by(ZaloGroupFeed.id).limit(BATCH)))
    for row in pending:
        numbered = row.kind in ('DON_BAN', 'DICH_VU')  # TUẤN 28/12: chỉ đánh số đơn bán chốt + phiếu dịch vụ mới
        seq = (session.scalar(select(func.max(ZaloGroupFeed.seq)).where(ZaloGroupFeed.day == today)) or 0) + 1
        body = _body(session, row, seq, today)
        if body is None:
            row.sent_at = now  # bỏ, không đánh số
            session.commit()
            continue
        row.day, row.seq = today, (seq if numbered else None)
        _send(session, row, body, chats, send, now)
        count += 1
    return count


def sample_texts(session) -> list[str]:
    """Mẫu tin lấy từ phiếu/đơn thật gần nhất: Mực định kỳ, sửa chữa, đơn bán chốt. Chỉ để xem thử."""
    out = []
    for kind in ('MUC_DINH_KY', 'SUA_TAI_CHO'):
        t = session.scalar(_not_test(ServiceTicket).where(ServiceTicket.kind == kind, ServiceTicket.status != 'DA_HUY')
                           .order_by(ServiceTicket.id.desc()).limit(1))
        if t is not None:
            out.append(ticket_text(session, t, len(out) + 1))
    o = session.scalar(_not_test(SalesOrder).where(SalesOrder.status.in_(('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO')))
                       .order_by(SalesOrder.id.desc()).limit(1))
    if o is not None:
        out.append(order_text(session, o, len(out) + 1))
    return out


def send_sample_to_me(session, user: User) -> int:
    """Nút Gửi mẫu vào Zalo của tôi: tin chào + mẫu tin đơn thật gần nhất vào Zalo riêng của giám đốc đang bấm.
    Không ghi nhật ký nhóm, không đánh số thật."""
    from . import zalo_bot, zalo_nhom
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc gửi thử.', status=403)
    chat = zalo_nhom.private_chat(session, user)
    if chat is None:
        raise BusinessError('NO_ZALO', 'Zalo của anh chưa gắn với tài khoản này. Mở Tin nhắn Zalo, chọn hội thoại của anh, gắn nhân viên.')
    texts = [greeting(_local(_now()).date())] + sample_texts(session)
    for body in texts:
        zalo_bot.send_text(session, chat, '[MẪU THỬ]\n' + body, None, 'thong_bao', hold=False)
    return len(texts)


def send_test(session, user: User) -> int:
    """Nút Gửi thử tin chào: gửi ngay vào các nhóm đã tích, không ghi nhật ký nên 07:30 vẫn gửi."""
    from . import zalo_bot
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc gửi thử.', status=403)
    chats = targets(session)
    for chat in chats:
        zalo_bot.send_text(session, chat, greeting(_local(_now()).date()), None, 'thong_bao', hold=False)
    return len(chats)
