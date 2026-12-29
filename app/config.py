"""Cấu hình đọc từ biến môi trường (file .env trên máy chủ, không đưa lên GitHub)."""
from functools import lru_cache
from datetime import date, time

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_VAT_RATE = 8
ALERT_RECEIPT_PENDING_DAYS = 1
ALERT_DEBT_DAYS = 30
ALERT_SLOW_STOCK_DAYS = 90
ALERT_CLOSING_LOOKBACK_DAYS = 7


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="TD_", extra="ignore")

    database_url: str = "postgresql+psycopg://thanhduc:thanhduc@localhost:5432/thanhduc"
    # Khóa ký phiên đăng nhập. Bắt buộc đặt chuỗi ngẫu nhiên dài trên máy chủ thật.
    secret_key: str = "change-me"
    token_minutes: int = 12 * 60
    # Dot · Tích hợp (05/12/2026): cửa /dot/v1 cho Dot chạy bên ngoài (OpenAI) gọi qua tên miền. Mặc định tắt;
    # bật bằng TD_DOT_ENABLED=true sau khi anh tạo khóa. Yêu cầu ký HMAC phải lệch giờ không quá dot_clock_skew_seconds.
    dot_enabled: bool = False
    dot_clock_skew_seconds: int = Field(default=300, ge=30, le=900)
    # Phiên đăng nhập trên web tự gia hạn khi còn dùng (TUẤN 11/11/2026): bỏ không dùng quá web_idle_days thì phải đăng nhập lại,
    # và dù dùng liên tục cũng phải đăng nhập lại sau web_max_days kể từ lần nhập mật khẩu. Đổi mật khẩu, khóa tài khoản vẫn văng ngay.
    web_idle_days: int = Field(default=7, ge=1, le=90)
    web_max_days: int = Field(default=30, ge=1, le=365)
    search_limit: int = 20
    supplier_hold_alert_days: int = Field(default=30, ge=0, le=36500)
    supplier_debt_alert_days: int = Field(default=30, ge=0, le=365)
    pending_alert_days: int = Field(default=30, ge=0, le=36500)
    advance_max_pct: int = Field(default=50, ge=0, le=100)
    commission_start: date = date(2027, 1, 1)
    service_warranty_days: int = Field(default=90, ge=0, le=36500)
    # Lịch làm việc chuẩn (TUẤN 25/10/2026): sáng 07:30–11:30, chiều 13:30–17:30, thứ 2 – thứ 7,
    # Chủ nhật và ngày lễ nghỉ (ngày lễ nhập ở Nhân sự > Chấm công > Ngày lễ).
    work_start: time = time(7, 30)
    work_end: time = time(17, 30)
    lunch_start: time = time(11, 30)   # cuối ca sáng
    lunch_end: time = time(13, 30)     # đầu ca chiều
    punch_early_minutes: int = Field(default=30, ge=0, le=180)  # nút Vào ca hiện trước ca bấy nhiêu phút
    auto_out_time: time = time(19, 0)  # quên bấm Ra ca: trễ nhất app tự ghi Ra ca lúc này (TUẤN 27/10/2026)
    work_days: tuple[int, ...] = (0, 1, 2, 3, 4, 5)  # TD_WORK_DAYS='[0,1,2,3,4,5]', Monday=0
    # Tự điền giờ hẹn khi nhận đơn dịch vụ không chọn hẹn (TUẤN 17/12/2026): trước 10:00 hẹn sau giờ lên đơn
    # 30 phút; từ 10:00 hẹn đầu giờ chiều (lunch_end); từ 16:00 hẹn đầu giờ sáng ngày làm việc kế tiếp.
    auto_appointment_minutes: int = Field(default=30, ge=0, le=240)
    auto_appointment_afternoon_from: time = time(10, 0)
    auto_appointment_next_day_from: time = time(16, 0)
    late_grace_minutes: int = Field(default=10, ge=0, le=120)
    off_hours_start: time = time(6, 0)
    off_hours_end: time = time(21, 0)

    @model_validator(mode='after')
    def valid_work_schedule(self):
        if self.work_start >= self.work_end or self.off_hours_start >= self.off_hours_end:
            raise ValueError('Giờ bắt đầu phải trước giờ kết thúc')
        if not self.work_start < self.lunch_start < self.lunch_end < self.work_end:
            raise ValueError('Giờ nghỉ trưa phải nằm trong giờ làm việc')
        if self.auto_out_time <= self.work_end:
            raise ValueError('Giờ tự động ra ca trễ nhất phải sau giờ kết thúc ca')
        if not self.work_days or any(d < 0 or d > 6 for d in self.work_days):
            raise ValueError('Ngày làm việc từ 0 (thứ 2) đến 6 (Chủ nhật)')
        return self

    # Thợ tự nhận phiếu dịch vụ chưa giao (TUẤN 04/11/2026): số phút phiếu mới hiện ở màn tất cả thợ, 0 là tắt;
    # thợ đang có từ self_claim_max_open việc mở trở lên thì không tự nhận thêm.
    self_claim_minutes: int = Field(default=30, ge=0, le=480)
    self_claim_max_open: int = Field(default=2, ge=1, le=50)
    # Thợ tự tạo phiếu phát sinh (nút + màn thợ, TUẤN 05/12/2026): công tắc chung, mặc định bật cho mọi thợ.
    tho_tao_phieu: bool = True

    # Cổng AWAI (Siêu Tốc Việt) R1, TUẤN 02/12/2026: công tắc tổng, mặc định TẮT. Bật bằng TD_AWAI_ENABLED=true trong deploy/.env.
    # Tắt là mọi yêu cầu AWAI bị từ chối ngay (503), kể cả khi khóa còn hiệu lực.
    awai_enabled: bool = False
    awai_key_days: int = Field(default=90, ge=1, le=365)
    awai_link_days: int = Field(default=30, ge=1, le=180)
    awai_rate_key_per_min: int = Field(default=60, ge=1, le=1000)
    awai_rate_user_per_min: int = Field(default=20, ge=1, le=500)
    awai_clock_skew_seconds: int = Field(default=300, ge=30, le=900)
    # R2 phong bì ký HMAC (bản thử, chưa nối mạng): 2 khóa độc lập theo chiều, mỗi khóa ≥ 32 byte. Trống = từ chối mọi phong bì.
    awai_task_key: str = ''
    awai_result_key: str = ''

    # Cổng chỉ đọc /one/v1 cho Office AI ONE (TUẤN 11/12/2026, docs/one-api.md): công tắc tổng, mặc định TẮT.
    # Bật bằng TD_ONE_API_ENABLED=true trong deploy/.env sau khi nối mạng thanhduc_one_feed và tạo khóa loại one.
    one_api_enabled: bool = False
    one_rate_per_min: int = Field(default=120, ge=1, le=10000)
    one_rate_per_day: int = Field(default=20000, ge=1, le=1000000)
    one_statement_timeout_seconds: int = Field(default=20, ge=1, le=120)

    # Gửi Zalo tin anh duyệt trong ONE (TUẤN 13/12/2026, app/one_outbox.py): ONE quyết danh sách nhắc nợ/hỏi thăm,
    # app chỉ gửi qua Zalo Bot. Trống một trong hai thì không chạy. Khóa one_app_… tạo ở ONE › App kết nối (quyền Gửi Zalo).
    one_url: str = ''
    one_outbox_key: str = ''
    one_outbox_every_minutes: int = Field(default=2, ge=1, le=60)
    # Người lạ nhắn Zalo Bot → khách hỏi trong ONE (app/one_khach_hoi.py), cùng khóa, cần quyền "Gửi khách hỏi mới".
    one_zalo_inquiries: bool = True
    # ONE quyết, app chỉ gửi (TUẤN 14/12/2026, app/one_outbox.py one_decides): bật khi đã nối ONE (TD_ONE_URL + khóa)
    # thì app thôi tự nhắc nợ kế toán thứ Hai, thôi gửi danh sách "Khách lâu chưa gọi mực", không lập đợt ZNS nhắc mực,
    # và báo cáo sáng gửi giám đốc là bản tin sáng của ONE (TUẤN chọn "Chỉ giữ bản ONE", app/morning_report.py).
    # Khách nào được nhắc do ONE quyết và gửi qua one_outbox. Mặc định tắt: chưa nối ONE thì giữ nguyên như cũ.
    one_quyet_nhac: bool = False
    # Chỉ tiêu doanh thu từng nhân viên kinh doanh do ONE chia (TUẤN 20/12/2026 "ONE chia, app QL nhận", app/one_chi_tieu.py):
    # cùng khóa ONE, cần quyền "Đọc chỉ tiêu ONE chia". Tháng đã có số ONE thì ô doanh thu riêng từng người khóa sửa tay.
    one_chi_tieu: bool = True
    # Nhắn Zalo giám đốc khi ONE hỏng (TUẤN 25/12/2026, app/one_bao_hong.py): cùng khóa ONE, quyền "Đọc bản tin sáng".
    one_bao_hong: bool = True
    # Giám đốc hỏi ONE qua Zalo (TUẤN 26/12/2026, app/one_hoi.py): cùng khóa ONE, quyền "Hỏi ONE thay giám đốc".
    one_hoi: bool = True

    # Tin nhắn Zalo Bot (TUẤN 05/11/2026). Trống thì webhook từ chối mọi yêu cầu.
    zalo_bot_token: str = ''
    zalo_webhook_secret: str = ''
    zalo_webhook_url: str = 'https://quanlythanhduc.com/zalo/webhook'
    # Trợ lý Zalo (TUẤN duyệt 05/11/2026): hỏi tồn kho, đơn nháp. Khóa OpenAI dùng chung với Đăng web.
    openai_api_key: str = ''
    zalo_ai_model: str = 'gpt-5-mini'
    # Báo điều phối qua Zalo (TUẤN 05/11/2026): phiếu cần giao, sắp trễ hẹn, thợ báo trễ. TD_DISPATCH_ZALO=false để tắt.
    dispatch_zalo: bool = True
    # Báo cáo sáng qua Zalo cho giám đốc (TUẤN duyệt 05/11/2026). TD_MORNING_REPORT=false để tắt; giờ gửi TD_MORNING_REPORT_TIME.
    morning_report: bool = True
    # Nhóm Zalo chung (TUẤN 28/12/2026): chào 07:30 + đơn chốt/phiếu DV mới có số thứ tự. TD_GROUP_FEED=false để tắt.
    group_feed: bool = True
    morning_report_time: time = time(7, 30)
    # Nhắc nợ quá hạn qua Zalo cho kế toán, sáng thứ Hai (TUẤN duyệt 06/11/2026). TD_DEBT_REMINDER=false để tắt.
    debt_reminder: bool = True
    debt_reminder_time: time = time(7, 45)
    # Nhắc phiếu sản xuất đọng (TUẤN duyệt 06/11/2026). Mốc tính theo giờ làm việc (8 giờ = 1 ngày làm việc).
    # TD_SX_STALE_ZALO=false để tắt Zalo; chuông và ô Đọng vẫn chạy. Giờ gửi TD_SX_STALE_ZALO_TIMES='["08:00","13:45"]'.
    sx_stale_new_hours: int = Field(default=8, ge=1, le=200)      # phiếu Mới chưa bắt đầu
    sx_stale_work_hours: int = Field(default=16, ge=1, le=400)    # Đang làm quá lâu
    sx_stale_receive_hours: int = Field(default=4, ge=1, le=200)  # Hoàn thành chưa nhập kho
    sx_stale_zalo: bool = True
    sx_stale_zalo_times: tuple[time, ...] = (time(8, 0), time(13, 45))
    # Sáng đầu tuần (TUẤN duyệt 06/11/2026): khách lâu chưa gọi mực cho kinh doanh, báo cáo sản xuất tuần trước cho giám đốc.
    ink_call_zalo: bool = True
    ink_call_time: time = time(8, 0)
    sx_weekly_zalo: bool = True
    sx_weekly_time: time = time(7, 40)
    zalo_ai_per_person: int = Field(default=50, ge=1, le=1000)
    zalo_ai_per_day: int = Field(default=500, ge=1, le=10000)
    # Codex/Claude trên Z2: chờ tối đa bao nhiêu giây mỗi lượt; máy Z2 im quá bấy nhiêu giây thì coi như chưa chạy.
    zalo_z2_wait: int = Field(default=150, ge=10, le=600)
    zalo_z2_alive: int = Field(default=180, ge=60, le=3600)

    service_fee_group: str = 'Dịch vụ'
    sales_default_warehouse: str = '58'
    slot_sang: str = '07:30-11:30'
    slot_chieu: str = '13:30-17:30'

    @field_validator('slot_sang', 'slot_chieu')
    @classmethod
    def valid_slot(cls, value):
        import re
        from datetime import time
        if not re.fullmatch(r'\d{2}:\d{2}-\d{2}:\d{2}', value):
            raise ValueError('Khung giờ phải là HH:MM-HH:MM')
        start, end = (time.fromisoformat(v) for v in value.split('-'))
        if start >= end: raise ValueError('Giờ kết thúc phải sau giờ bắt đầu')
        return value

    # Bật trên máy chủ thật (HTTPS) để trình duyệt chỉ gửi cookie đăng nhập qua kết nối mã hóa.
    cookie_secure: bool = False
    # Vòng gửi Web Push (thông báo khi tắt màn hình). Test tắt để không chạy luồng nền.
    push_loop: bool = True
    # TD1: ghi số đo tốc độ mở màn (trang /toc-do). Tắt bằng TD_PERF_LOG=false nếu cần.
    perf_log: bool = True
    # Thư mục lưu tệp đính kèm (ảnh nghiệm thu, biên bản). Sao lưu cùng database.
    files_dir: str = "data/files"
    # Thư mục làm việc chung với máy đăng web (màn Đăng web); trên Z2 là ~/THANHDUC-WEB gắn vào /web.
    web_dir: str = "/web"
    max_upload_mb: int = 15
    # Tủ hồ sơ công ty (29/12/2026): giấy tờ scan, hợp đồng, file Office tối đa 25 MB/tệp (TD_HO_SO_MAX_MB).
    ho_so_max_mb: int = 25
    company_name: str = 'CÔNG TY TNHH THƯƠNG MẠI DỊCH VỤ TIN HỌC THÀNH ĐỨC'
    company_address: str = 'Số 58 Đường Mã Lò, Phường Bình Trị Đông, Thành phố Hồ Chí Minh'
    company_phone: str = '028 6266 1869'
    company_hotline: str = '0888 304 668'
    company_tax_code: str = '0313015734'
    company_website: str = 'www.thanhduc.vn'
    company_email: str = 'info@thanhduc.vn'
    # Trang /danh-gia (TUẤN 17/12/2026): link viết đánh giá Google Maps của cửa hàng (vd https://g.page/r/.../review).
    # Nút "Đánh giá" trong mẫu ZNS hỏi thăm trỏ về https://<tên miền>/danh-gia; trống thì trang báo chưa cài.
    google_review_url: str = ''


@lru_cache
def get_settings() -> Settings:
    return Settings()
