"""Ô nguồn khách trên báo giá / đơn bán cho Growth OS (TUẤN duyệt 16/11/2026, mẫu Awbm3EFjRHr8jPTUkscGN2).

Không bắt buộc. Nguồn = ô xổ xuống 9 mục; mã chiến dịch gõ tự do, app viết hoa, đối chiếu với Growth OS sau;
mã đơn web/sàn chỉ hiện khi nguồn là Web, Shopee, TikTok Shop.
"""
import re

SOURCES = (('WEB', 'Web'), ('GOOGLE_MAPS', 'Google Maps'), ('FACEBOOK', 'Facebook'), ('ZALO', 'Zalo'),
           ('SHOPEE', 'Shopee'), ('TIKTOK_SHOP', 'TikTok Shop'), ('KHACH_CU', 'Khách cũ'), ('GIOI_THIEU', 'Giới thiệu'),
           ('CUA_HANG', 'Đi ngang cửa hàng'), ('KHAC', 'Khác'))
LABELS = dict(SOURCES)
MARKET = ('WEB', 'SHOPEE', 'TIKTOK_SHOP')
QUOTE_FIELDS = ('lead_source', 'campaign_code', 'lead_ref')
ORDER_FIELDS = QUOTE_FIELDS + ('web_order_ref',)
# Nút "Tạo báo giá" trong Office AI ONE mở /bao-gia/moi?one_ref=ONE-XXXXXXXX&source=<nguồn ONE>&campaign=<mã>
# (anh Tuấn chốt 11/12/2026). Chỉ điền sẵn ô nguồn khách; không có SĐT/tên trên đường dẫn, người bán vẫn chọn khách.
ONE_REF = re.compile(r'ONE-[0-9A-F]{8}')
ONE_CAMPAIGN = re.compile(r'[A-Z0-9][A-Z0-9_-]{0,39}')
ONE_SOURCES = {'website': 'WEB', 'google_maps': 'GOOGLE_MAPS', 'google_ads': 'WEB', 'facebook': 'FACEBOOK',
               'zalo': 'ZALO', 'referral': 'GIOI_THIEU'}


def raw(form, order=False) -> dict:
    """Chuỗi người gõ. Form không có khối nguồn khách (ô lead_source) thì trả {} để giữ nguyên giá trị cũ."""
    if 'lead_source' not in form:
        return {}
    out = {f: str(form.get(f, '') or '').strip() for f in (ORDER_FIELDS if order else QUOTE_FIELDS)}
    if order and out.get('lead_source') not in MARKET:
        out['web_order_ref'] = ''  # ô bị ẩn: không giữ mã cũ đã gõ trước khi đổi nguồn
    return out


def from_one(params) -> dict:
    """Ô nguồn khách điền sẵn từ đường dẫn ONE; giá trị sai mẫu thì bỏ, không có mã ONE thì {}."""
    ref = str(params.get('one_ref', '') or '').strip().upper()
    if not ONE_REF.fullmatch(ref):
        return {}
    campaign = str(params.get('campaign', '') or '').strip().upper()
    source = str(params.get('source', '') or '').strip().lower()
    return {'lead_ref': ref, 'lead_source': ONE_SOURCES.get(source, 'KHAC') if source else '',
            'campaign_code': campaign if ONE_CAMPAIGN.fullmatch(campaign) else ''}


def from_web(session, user, params) -> dict:
    """Mở từ Khách web (app/khach_web.py): điền nguồn Web, mã chiến dịch và mã yêu cầu. Chỉ yêu cầu người này được xem."""
    from .. import khach_web
    from ..models import WebRequest
    raw = str(params.get('khach_web', '') or '')
    row = session.get(WebRequest, int(raw)) if raw.isascii() and raw.isdigit() and len(raw) < 16 else None
    if row is None or (row.owner_id != user.id and not khach_web.can_all(user)):
        return {}
    return {'lead_ref': f'WEB-{row.ext_id}'[:40], 'lead_source': 'WEB', 'campaign_code': row.campaign_code}


def label(code) -> str:
    return LABELS.get(code or '', '')
