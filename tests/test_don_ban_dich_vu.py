"""Dòng Khác trên đơn bán gợi ý dịch vụ một giá từ Bảng giá (TUẤN chọn 30/12/2026)."""
from app import price_book
from test_my_work import people, purchase_people
from test_web import service_login


def test_goi_y_dich_vu_mot_gia(db,people,client):
    p=people
    price_book.save_service(db,p['director'],dict(kind='PHI',name='Nạp mực máy in',customer_name='Dịch vụ nạp mực máy in',loai='DV',cach='MOT',unit='hộp',price='90.000'))
    price_book.save_service(db,p['director'],dict(kind='PHI',name='Vệ sinh máy theo model',loai='DV',cach='MODEL',price=''))
    price_book.save_service(db,p['director'],dict(kind='PHI',name='Công lắp đặt cũ',loai='DV',cach='MOT',price='50.000',active='0'))
    service_login(client,p['sales'])
    r=client.get('/don-ban/tim-dich-vu',params=dict(q='nap muc'))
    assert r.status_code==200
    assert 'data-name="Dịch vụ nạp mực máy in"' in r.text and 'data-unit="hộp"' in r.text and 'data-price="90000"' in r.text
    r=client.get('/don-ban/tim-dich-vu',params=dict(q=''))
    assert 'nạp mực máy in' in r.text and 'theo model' not in r.text and 'Công lắp đặt cũ' not in r.text
    assert 'gõ tay' in client.get('/don-ban/tim-dich-vu',params=dict(q='khong co')).text
    page=client.get('/don-ban/moi');assert page.status_code==200 and 'data-svc-options' in page.text

