"""Trang /danh-gia (TUẤN 17/12/2026): nút đánh giá Google trong tin ZNS hỏi thăm; trong Zalo hướng dẫn mở bằng trình duyệt."""
import pytest

from app.config import get_settings

URL = 'https://g.page/r/CTD-thu/review'
ZALO_IOS = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Zalo iOS/25.12'
SAFARI = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile/15E148 Safari/604.1'


@pytest.fixture
def review_url(monkeypatch):
    def set_url(url):
        monkeypatch.setenv('TD_GOOGLE_REVIEW_URL', url)
        get_settings.cache_clear()
    yield set_url
    monkeypatch.delenv('TD_GOOGLE_REVIEW_URL', raising=False)
    get_settings.cache_clear()


def test_browser_goes_straight_to_google(client, review_url):
    review_url(URL)
    r = client.get('/danh-gia', headers={'user-agent': SAFARI}, follow_redirects=False)
    assert r.status_code == 302 and r.headers['location'] == URL and r.headers['cache-control'] == 'no-store'


def test_zalo_shows_open_in_browser_steps(client, review_url):
    review_url(URL)
    r = client.get('/danh-gia', headers={'user-agent': ZALO_IOS})
    assert r.status_code == 200 and 'Mở bằng trình duyệt' in r.text and 'Safari' in r.text and URL in r.text
    assert 'noindex' in r.headers['x-robots-tag']


def test_not_set_or_not_google_never_redirects(client, review_url):
    for bad in ('', 'http://g.page/r/x/review', 'https://evil.example/review', 'https://g.page.evil.example/x', 'https://evilgoogle.com/review', 'https://evil.com/?u=g.page'):
        review_url(bad)
        r = client.get('/danh-gia', headers={'user-agent': SAFARI}, follow_redirects=False)
        assert r.status_code == 503 and 'đang được cập nhật' in r.text and 'location' not in r.headers
