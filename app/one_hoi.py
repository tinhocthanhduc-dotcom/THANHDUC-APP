"""Giám đốc hỏi thêm ONE qua Zalo. Từ 30/12/2026 câu tổng hợp thường ngày app tự trả lời (app/hoi_tong_hop.py), ONE tắt không ảnh hưởng.

Hỏi ONE (TUẤN 26/12/2026 "làm theo thứ tự", đợt 4 kế hoạch nâng cấp ONE; ONE-228).

Trợ lý Zalo có thêm công cụ hoi_one, chỉ khi người hỏi là giám đốc và app đã nối ONE. ONE có sẵn danh mục câu hỏi, tự tính
số từ dữ liệu app gửi sang (POST /ext/v1/ask, cùng khóa TD_ONE_OUTBOX_KEY, quyền "Hỏi ONE thay giám đốc").
- App gửi NGUYÊN VĂN mỗi câu trả lời của ONE thành một tin riêng, ngay khi có (AI hỏng lượt sau thì giám đốc vẫn nhận được).
  AI không nhìn thấy số nên không đọc sai, tên khách và số nợ không đi tới AI: tin mang kind = KIND, đoạn chat trước gửi kèm
  cho AI (truong_nhom_chat.history) chỉ ghi SEEN thay cho nội dung.
- ONE không trả lãi, giá vốn qua đường này. Chỉ đọc, không gửi gì cho khách.
- Tắt: TD_ONE_HOI=false, hoặc bỏ tích quyền ở ONE › App kết nối.
"""
from . import one_outbox
from .config import get_settings

MAX_QUESTION, MAX_TEXT, MAX_CALLS = 200, 1900, 3
DONE = 'XONG'
KIND, SEEN = 'hoi_one', '[Đã trả lời bằng số liệu]'  # chung cho câu của app (hoi_tong_hop) và của ONE
MORE = '\n… (còn nữa, mở ONE để xem hết)'
ABILITY = 'hỏi thêm ONE câu tổng hợp ngoài danh mục của app'
RULE = f"""- Câu tổng hợp không thuộc chủ đề nào của tong_hop và công cụ khác cũng không trả lời được, hoặc người hỏi nói rõ "hỏi ONE", thì dùng hoi_one.
  Kết quả của ONE được app gửi nguyên văn cho người hỏi: bạn không chép lại, không nói số. Không còn gì khác để trả lời thì viết đúng một chữ {DONE}.
"""
TOOL = dict(type='function', function=dict(
    name='hoi_one', description='Hỏi ONE một câu tổng hợp về công ty. ONE tự tính và app gửi thẳng câu trả lời cho người hỏi. '
    'ONE chưa hiểu thì trả goi_y: chọn câu gần ý nhất trong goi_y rồi hỏi lại đúng câu đó, không câu nào hợp thì nói ONE chưa trả lời được.',
    parameters=dict(type='object', required=['cau_hoi'], additionalProperties=False, properties=dict(
        cau_hoi=dict(type='string', description='Một câu tiếng Việt có dấu, ngắn, gồm cả thời gian nếu có. Ví dụ: Tháng này ai nợ nhiều nhất')))))


def enabled(user) -> bool:
    return bool(user is not None and 'director' in (user.roles or []) and get_settings().one_hoi and one_outbox.configured())


def handler(send, errors: list[str]):
    """Công cụ hoi_one cho một tin Zalo; mỗi câu trả lời nguyên văn được `send` ngay. `errors`: câu báo khi ONE không trả lời."""
    sent = []

    def failed(reason):
        errors.append(reason)
        return dict(loi=reason)
    calls = []

    def ask(args):
        question = ' '.join(str(args.get('cau_hoi') or '').split())[:MAX_QUESTION]
        if not question:
            return dict(loi='Thiếu câu hỏi.')
        if len(calls) >= MAX_CALLS:
            return dict(loi='Đã hỏi ONE đủ số lần cho tin này.')
        calls.append(question)
        try:
            data = one_outbox._request('POST', '/ext/v1/ask', dict(question=question))
        except one_outbox.OneError as exc:
            if exc.status in (401, 403):
                return failed('ONE chưa cho app hỏi. Anh vào ONE › App kết nối, tích quyền "Hỏi ONE thay giám đốc qua Zalo".')
            if exc.status == 404:
                return failed('ONE đang chạy bản cũ, chưa có phần hỏi bằng lời.')
            return failed('ONE chưa trả lời được lúc này.')
        text = data.get('text') if isinstance(data, dict) else None
        if not (isinstance(text, str) and text.strip()):
            return failed('ONE trả dữ liệu sai dạng.')
        if data.get('understood') is not True:
            errors.append('ONE chưa hiểu câu này. Anh hỏi cách khác hoặc mở ONE › Hỏi ONE.')
            hints = data.get('suggestions')
            return dict(loi='ONE chưa hiểu câu này.', goi_y=[h[:100] for h in hints if isinstance(h, str)][:7] if isinstance(hints, list) else [])
        text = text.strip()
        if text not in sent:
            sent.append(text)
            send(text if len(text) <= MAX_TEXT else text[:MAX_TEXT - len(MORE)].rstrip() + MORE)
        return dict(da_gui_nguyen_van='ONE')
    return ask


def rest(answers: list[str], errors: list[str], said: str) -> str:
    """Phần AI nói thêm sau câu của ONE ('' là không cần gửi gì nữa). Không bao giờ gửi chữ XONG cho giám đốc."""
    said = said.strip()
    if said and said.rstrip('.!').strip().upper() != DONE:
        return said
    return '' if answers else errors[-1] if errors else ''
