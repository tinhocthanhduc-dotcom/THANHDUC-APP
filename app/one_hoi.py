"""Giám đốc hỏi ONE qua Zalo (TUẤN 26/12/2026 "làm theo thứ tự", đợt 4 kế hoạch nâng cấp ONE; ONE-228).

Trợ lý Zalo có thêm công cụ hoi_one, chỉ khi người hỏi là giám đốc và app đã nối ONE. ONE có sẵn danh mục câu hỏi, tự tính
số từ dữ liệu app gửi sang (POST /ext/v1/ask, cùng khóa TD_ONE_OUTBOX_KEY, quyền "Hỏi ONE thay giám đốc").
- App gửi NGUYÊN VĂN câu trả lời của ONE; AI không nhìn thấy số nên không đọc sai, tên khách và số nợ không đi tới AI.
- ONE không trả lãi, giá vốn qua đường này. Chỉ đọc, không gửi gì cho khách.
- Tắt: TD_ONE_HOI=false, hoặc bỏ tích quyền ở ONE › App kết nối.
"""
from . import one_outbox
from .config import get_settings

MAX_QUESTION, MAX_TEXT, MAX_CALLS = 200, 1900, 3
DONE = 'XONG'
ABILITY = 'hỏi ONE (ai nợ nhiều nhất, khách nào lâu không mua, cần nhập hàng gì, hàng tồn lâu, việc quá hạn...)'
RULE = f"""- Câu hỏi tổng hợp cả công ty (ai nợ nhiều nhất, nợ quá hạn, khách mua nhiều nhất, khách lâu không mua, hàng bán chạy, hàng tồn lâu,
  cần nhập gì, nợ nhà cung cấp, báo giá sửa chưa trả lời, máy chưa lấy, sắp hết bảo hành, việc quá hạn) thì dùng hoi_one.
  Kết quả của ONE được app gửi nguyên văn cho người hỏi: bạn không chép lại, không nói số. Không còn gì khác để trả lời thì viết đúng một chữ {DONE}.
"""
TOOL = dict(type='function', function=dict(
    name='hoi_one', description='Hỏi ONE một câu tổng hợp về công ty. ONE tự tính và app gửi thẳng câu trả lời cho người hỏi. '
    'ONE chưa hiểu thì trả goi_y: chọn câu gần ý nhất trong goi_y rồi hỏi lại đúng câu đó, không câu nào hợp thì nói ONE chưa trả lời được.',
    parameters=dict(type='object', required=['cau_hoi'], additionalProperties=False, properties=dict(
        cau_hoi=dict(type='string', description='Một câu tiếng Việt có dấu, ngắn, gồm cả thời gian nếu có. Ví dụ: Tháng này ai nợ nhiều nhất')))))


def enabled(user) -> bool:
    return bool(user is not None and 'director' in (user.roles or []) and get_settings().one_hoi and one_outbox.configured())


def handler(answers: list[str]):
    """Công cụ hoi_one cho một tin Zalo; câu trả lời nguyên văn dồn vào `answers`."""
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
                return dict(loi='ONE chưa cho app hỏi. Nhờ giám đốc vào ONE › App kết nối, tích quyền "Hỏi ONE thay giám đốc qua Zalo".')
            if exc.status == 404:
                return dict(loi='ONE đang chạy bản cũ, chưa có phần hỏi bằng lời.')
            return dict(loi='ONE chưa trả lời được lúc này.')
        text = data.get('text') if isinstance(data, dict) else None
        if not (isinstance(text, str) and text.strip()):
            return dict(loi='ONE trả dữ liệu sai dạng.')
        if data.get('understood') is not True:
            hints = data.get('suggestions')
            return dict(loi='ONE chưa hiểu câu này.', goi_y=[h[:100] for h in hints if isinstance(h, str)][:7] if isinstance(hints, list) else [])
        if text not in answers:
            answers.append(text.strip()[:MAX_TEXT])
        return dict(da_gui_nguyen_van=True)
    return ask


def combine(answers: list[str], said: str) -> str:
    """Tin gửi giám đốc: câu của ONE trước, phần AI nói thêm (nếu có) sau."""
    said = said.strip()
    return '\n\n'.join([*answers, *([] if said.rstrip('.').upper() == DONE else [said])])
