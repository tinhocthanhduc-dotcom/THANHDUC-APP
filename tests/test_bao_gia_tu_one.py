"""Nút "Tạo báo giá" trong Office AI ONE mở /bao-gia/moi điền sẵn nguồn khách + mã khách hỏi (anh Tuấn chốt 11/12/2026)."""
import re

from app.web import lead
from test_web import stock_catalog, web_login  # noqa: F401


def test_from_one_keeps_only_valid_values():
    assert lead.from_one({'one_ref': 'one-1a2b3c4d', 'source': 'website', 'campaign': 'td136x'}) == \
        {'lead_ref': 'ONE-1A2B3C4D', 'lead_source': 'WEB', 'campaign_code': 'TD136X'}
    assert lead.from_one({'one_ref': 'ONE-1A2B3C4D', 'source': 'phone_call', 'campaign': '<b>'}) == \
        {'lead_ref': 'ONE-1A2B3C4D', 'lead_source': 'KHAC', 'campaign_code': ''}
    assert lead.from_one({'one_ref': 'ONE-1A2B3C4D'})['lead_source'] == ''
    assert lead.from_one({'one_ref': '0912345678', 'source': 'zalo'}) == {}
    assert lead.from_one({}) == {}


def test_new_quote_page_prefilled_from_one(client, web_login, stock_catalog):  # noqa: F811
    web_login('one.kd', 'sales')
    page = client.get('/bao-gia/moi?one_ref=ONE-1A2B3C4D&source=facebook&campaign=TD136X').text
    assert 'name="lead_ref" value="ONE-1A2B3C4D"' in page
    assert re.search(r'<option value="FACEBOOK" selected>', page)
    assert 'name="campaign_code" value="TD136X"' in page
    plain = client.get('/bao-gia/moi?one_ref=bad&source=facebook').text
    assert 'name="lead_ref" value=""' in plain and not re.search(r'value="FACEBOOK" selected', plain)
