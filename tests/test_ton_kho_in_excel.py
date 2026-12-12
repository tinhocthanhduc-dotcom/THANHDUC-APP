"""In danh sách tồn kho và Xuất Excel theo bộ lọc trang Tồn kho (TUẤN 12/12/2026)."""
from tests.test_web import stock_create_web, web_login, stock_catalog  # noqa: F401 (fixture + helper)


def _excel_rows(r):
    assert r.content[:2] == b'\xff\xfe'  # UTF-16 có BOM, như Excel bảng giá (Office 2010)
    return [line.split('\t') for line in r.content.decode('utf-16').split('\r\n')]


def test_ton_kho_co_nut_in_va_excel_giu_bo_loc(client, web_login, stock_catalog):
    csrf = web_login('thu.kho', 'warehouse')
    stock_create_web(client, csrf, action='post')
    page = client.get('/ton-kho?kho=K58&q=muc').text
    assert 'href="/ton-kho/in?kho=K58&amp;q=muc"' in page and 'href="/ton-kho/excel?kho=K58&amp;q=muc"' in page
    assert 'In danh sách' in page and 'Xuất Excel' in page
    # Ô tìm lọc trực tiếp (phan=1) cũng trả nút theo bộ lọc mới.
    assert 'href="/ton-kho/excel?q=TD-0001"' in client.get('/ton-kho?q=TD-0001&phan=1').text


def test_in_danh_sach_ton_kho(client, web_login, stock_catalog):
    csrf = web_login('thu.kho', 'warehouse')
    stock_create_web(client, csrf, action='post')
    web_login('ke.toan', 'finance')  # giá vốn, giá trị tồn chỉ kế toán/giám đốc (TUẤN 12/12)
    r = client.get('/ton-kho/in?kho=K58')
    assert r.status_code == 200, r.text
    page = r.text
    assert 'DANH SÁCH TỒN KHO' in page and 'TD-0001' in page and 'Mực in' in page
    assert 'Kho K58' in page and '240.000' in page and 'TỔNG GIÁ TRỊ TỒN' in page
    assert 'Thủ kho' in page and 'In / Lưu PDF' in page
    assert '>Kiểm tay<' in page and '>Đang giữ<' not in page and '>Có thể dùng<' not in page and '>Tối thiểu<' not in page
    assert 'class="sidebar' not in page  # trang in đứng một mình, không menu
    page = client.get('/ton-kho/in?q=Drum').text
    assert 'TD-0001' not in page and 'Không có tồn kho phù hợp' in page


def test_xuat_excel_ton_kho_theo_bo_loc(client, web_login, stock_catalog):
    csrf = web_login('thu.kho', 'warehouse')
    stock_create_web(client, csrf, action='post')
    web_login('ke.toan', 'finance')
    r = client.get('/ton-kho/excel?kho=K58')
    assert r.status_code == 200
    assert 'attachment' in r.headers['content-disposition'] and '.csv' in r.headers['content-disposition']
    rows = _excel_rows(r)
    assert rows[0][0].startswith('DANH SÁCH TỒN KHO')
    head = next(x for x in rows if x and x[0] == 'Khu')
    assert head[1:3] == ['Mã hàng', 'Tên hàng'] and 'Giá trị' in head
    line = next(x for x in rows if len(x) > 1 and x[1] == 'TD-0001')
    assert line[head.index('Tồn')] == '2' and line[head.index('Giá trị')] == '240000'
    assert line[head.index('Giá vốn TB')] == '120000' and line[head.index('Kho')] == 'K58'
    total = next(x for x in rows if x and x[0] == 'Tổng cộng')
    assert total[head.index('Giá trị')] == '240000' and len(total) == len(head)
    rows = _excel_rows(client.get('/ton-kho/excel?q=Drum'))
    assert not any(len(x) > 1 and x[1] == 'TD-0001' for x in rows)


def test_in_excel_ton_kho_ban_hang_xem_duoc_ky_thuat_khong(client, web_login, stock_catalog):
    csrf = web_login('thu.kho', 'warehouse')
    stock_create_web(client, csrf, action='post')
    web_login('ban.hang', 'sales')
    assert client.get('/ton-kho/in').status_code == 200
    assert client.get('/ton-kho/excel').status_code == 200
    assert client.get('/ton-kho/in?canh-bao=1').status_code == 403
    assert client.get('/ton-kho/excel?canh-bao=1').status_code == 403
    web_login('tho.a', 'technician')
    assert client.get('/ton-kho/in').status_code == 403
    assert client.get('/ton-kho/excel').status_code == 403


def test_gia_von_ton_kho_chi_ke_toan_giam_doc(client, web_login, stock_catalog):
    """TUẤN 12/12/2026: kho, bán hàng, điều phối không thấy Giá vốn TB / Giá trị ở trang, bản in, Excel."""
    csrf = web_login('thu.kho', 'warehouse')
    stock_create_web(client, csrf, action='post')
    for login, role in (('kho.hai', 'warehouse'), ('ban.hang', 'sales')):
        web_login(login, role)
        page = client.get('/ton-kho?kho=K58').text
        assert 'TD-0001' in page
        assert 'Giá vốn TB' not in page and 'Giá vốn bình quân' not in page and 'Tổng giá trị tồn' not in page and '240.000' not in page
        assert 'Giá trị tồn cao' not in page  # bỏ cách sắp xếp theo giá trị
        printed = client.get('/ton-kho/in?kho=K58').text
        assert 'TD-0001' in printed and 'Giá vốn TB' not in printed and 'TỔNG GIÁ TRỊ TỒN' not in printed and '240.000' not in printed
        rows = _excel_rows(client.get('/ton-kho/excel?kho=K58'))
        head = next(x for x in rows if x and x[0] == 'Khu')
        assert 'Giá vốn TB' not in head and 'Giá trị' not in head
        assert not any(x and x[0] == 'Tổng cộng' for x in rows)
        assert '240000' not in '\t'.join('\t'.join(x) for x in rows)
    web_login('giam.doc', 'director')
    page = client.get('/ton-kho?kho=K58').text
    assert 'Giá vốn TB' in page and '240.000' in page
