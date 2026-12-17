"""Khung hẹn theo giờ Việt Nam, dùng chung cho lõi và giao diện."""
from datetime import datetime, time, timedelta
from .config import get_settings
from .errors import BusinessError
from .service_sla import TZ

LABELS = {'SANG': 'Sáng', 'CHIEU': 'Chiều'}


def bounds(slot):
    raw = getattr(get_settings(), 'slot_' + slot.lower())
    return tuple(time.fromisoformat(value) for value in raw.split('-'))


def end(appointment, slot):
    if appointment is None or slot not in LABELS:
        return appointment
    return datetime.combine(appointment.astimezone(TZ).date(), bounds(slot)[1], TZ)


def validate(appointment, slot, now):
    if slot not in (None, 'SANG', 'CHIEU', 'GIO'):
        raise BusinessError('BAD_APPOINTMENT','Khung hẹn chưa hợp lệ.')
    if appointment is None:
        raise BusinessError('APPOINTMENT_REQUIRED', 'Phải chọn hẹn khách.')
    if appointment.tzinfo is None or end(appointment, slot) <= now:
        raise BusinessError('BAD_APPOINTMENT', 'Hẹn khách phải còn trong khung hoặc sau hiện tại.')
    if slot in LABELS and appointment.astimezone(TZ).timetz().replace(tzinfo=None) != bounds(slot)[0]:
        raise BusinessError('BAD_APPOINTMENT', 'Giờ bắt đầu chưa đúng khung hẹn.')


def choices(now, returning=False):
    local = now.astimezone(TZ); result = []
    for days, suffix in ((0, 'nay'), (1, 'mai')):
        for slot in LABELS:
            if returning and not days and slot == 'SANG':
                continue
            start = datetime.combine(local.date()+timedelta(days=days), bounds(slot)[0], TZ)
            if end(start, slot) > now:
                result.append(dict(value=f'{slot}:{start.date().isoformat()}', label=f'{LABELS[slot]} {suffix}'))
    return result


AUTO = 'TU_DONG'


def auto(session, now):
    """Giờ hẹn tự điền khi nhận đơn dịch vụ không chọn hẹn (TUẤN 17/12/2026).

    Trước 10:00: giờ lên đơn + 30 phút (không sớm hơn đầu ca sáng).
    Từ 10:00 đến trước 16:00: đầu giờ chiều 13:30; đơn đã qua 13:00 thì giờ lên đơn + 30 phút.
    Từ 16:00, hoặc lên đơn ngày nghỉ: đầu ca sáng ngày làm việc kế tiếp (bỏ Chủ nhật và ngày lễ).
    Mốc giờ đọc từ cấu hình, không cố định trong code."""
    from .models import AttendanceHoliday
    cfg = get_settings()
    local = now.astimezone(TZ)
    if local.second or local.microsecond:
        local = local.replace(second=0, microsecond=0) + timedelta(minutes=1)
    def working(day):
        return day.weekday() in cfg.work_days and session.get(AttendanceHoliday, day) is None
    def next_morning(day):
        for _ in range(60):
            if working(day):
                return datetime.combine(day, cfg.work_start, TZ), 'GIO'
            day += timedelta(days=1)
        raise BusinessError('BAD_APPOINTMENT', 'Không tìm được ngày làm việc để tự hẹn, chọn hẹn khách bằng tay.')
    day, clock = local.date(), local.time()
    if not working(day):
        return next_morning(day)
    if clock >= cfg.auto_appointment_next_day_from:
        return next_morning(day + timedelta(days=1))
    later = local + timedelta(minutes=cfg.auto_appointment_minutes)
    floor = cfg.work_start if clock < cfg.auto_appointment_afternoon_from else cfg.lunch_end
    return max(later, datetime.combine(day, floor, TZ)), 'GIO'


def auto_rule():
    cfg = get_settings(); hm = lambda t: t.strftime('%H:%M')
    return (f'Trước {hm(cfg.auto_appointment_afternoon_from)}: sau giờ lên đơn {cfg.auto_appointment_minutes} phút; '
            f'từ {hm(cfg.auto_appointment_afternoon_from)}: đầu giờ chiều {hm(cfg.lunch_end)}; '
            f'từ {hm(cfg.auto_appointment_next_day_from)}: sáng hôm sau {hm(cfg.work_start)} (bỏ Chủ nhật, ngày lễ).')


def parse(form, now, required=True):
    choice = str(form.get('appointment_choice', ''))
    if choice == AUTO and not required:
        return None, None
    slot = str(form.get('appointment_slot', '')) or None
    raw = str(form.get('appointment_at', '')).strip()
    if choice and choice != 'GIO':
        try:
            slot, day = choice.split(':')
            if slot not in LABELS: raise ValueError
            value = datetime.combine(datetime.fromisoformat(day).date(), bounds(slot)[0], TZ)
        except (ValueError, TypeError):
            raise BusinessError('BAD_APPOINTMENT', 'Khung hẹn chưa hợp lệ.')
    else:
        try:
            value = datetime.fromisoformat(raw) if raw else None
            if value and value.tzinfo is None: value = value.replace(tzinfo=TZ)
        except ValueError:
            raise BusinessError('BAD_APPOINTMENT', 'Ngày giờ hẹn chưa hợp lệ.')
        slot = 'GIO' if choice == 'GIO' else slot
    if required or value is not None:
        validate(value, slot, now)
    return value, slot


def label(appointment, slot, short=False):
    if appointment is None: return 'Chưa hẹn'
    local = appointment.astimezone(TZ)
    if slot in LABELS: return LABELS[slot] + ('' if short else ' '+local.strftime('%d/%m/%Y'))
    return local.strftime('%H:%M' if short else '%d/%m/%Y %H:%M')
