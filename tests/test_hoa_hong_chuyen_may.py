"""Hoa hồng chuyến nhận máy về xưởng / trả máy (TUẤN 30/11/2026): thợ sửa giữ % tiền công, mỗi chuyến nhận
hoặc trả máy một khoản cố định theo quy tắc Chuyến nhận/trả máy; một chuyến = cùng thợ, cùng khách, cùng ngày."""
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app import commissions as svc
from app.models import Customer, ServiceLine, ServiceStep, ServiceTicket
from test_ns3_kpi import p, purchase_people, stamp
from test_ns4_commissions import people, rule, receipt, JAN, FEB


@pytest.fixture
def crew(db, people, make_user):
    p = people
    p['tech2'] = make_user('chuyen.tho2', 'technician')
    db.add(Customer(code='KTD-000002', name='Khách hai', search_text='khach hai'));db.commit()
    return p


def workshop(db, p, number, brought_by='technician', brought='2027-01-03T09:00', repaired_by='tech2', returned_by='technician',
             returned='2027-01-10T15:00', customer='KTD-000001', action='transition', counter=False, done=True):
    t = ServiceTicket(number=number, customer_code=customer, kind='MANG_VE', symptom='Kẹt giấy', status='HOAN_THANH' if done else 'TAM_DUNG',
        hold_reason=None if done else 'CHO_SUA_XUONG', assignee_id=p[returned_by].id, created_by=p['dispatcher'].id,
        created_at=stamp(brought) - timedelta(hours=1), billing='THU_TIEN' if done else None, subtotal=500000 if done else None, vat_total=40000 if done else None,
        total=540000 if done else None, priced_at=stamp(returned) if done else None, receivable=540000 if done else None, repaired_by=p[repaired_by].id if repaired_by else None,
        counter_intake=counter)
    db.add(t);db.flush()
    if brought_by:
        db.add(ServiceStep(ticket_id=t.id, action='workshop', from_status='DANG_LAM', to_status='DANG_LAM', actor_id=p[brought_by].id,
                           assignee_id=p[brought_by].id, at=stamp(brought)))
    if done:
        db.add(ServiceStep(ticket_id=t.id, action=action, from_status='DANG_LAM', to_status='HOAN_THANH',
                           actor_id=p['reception' if action == 'counter_return' else returned_by].id, assignee_id=p[returned_by].id, at=stamp(returned)))
    if done:db.add(ServiceLine(ticket_id=t.id, line_no=1, kind='PHI', description='Tiền công', qty=1, unit_price=500000, vat_rate=8, amount=500000, vat_amount=40000))
    db.commit();return t


def trip_rows(db, month=JAN):
    return sorted(((r['source'], r['number'], r['user_id'], r['amount'], r['note']) for r in svc.draft(db, month)
                   if r['source'] in ('NHAN_MAY', 'TRA_MAY')), key=lambda x: (x[0], x[1]))


def test_repairer_keeps_percent_and_each_trip_pays_fixed(db, crew):
    p = crew
    rule(db, p, 'THO', service_kind='MANG_VE', pct=4, fixed_amount=10000)
    t = workshop(db, p, 'DV1');receipt(db, p, t, 540000)
    assert trip_rows(db) == []                                    # chưa có quy tắc chuyến: không tính, không báo thiếu
    rule(db, p, 'THO', service_kind='CHUYEN_MAY', pct=10, fixed_amount=5000)
    tech = p['technician'].id
    assert trip_rows(db) == [('NHAN_MAY', 'DV1', tech, 5000, 'Chuyến nhận máy về xưởng'),
                             ('TRA_MAY', 'DV1', tech, 5000, 'Chuyến trả máy')]
    fee = [r for r in svc.draft(db, JAN) if r['source'] == 'PHIEU_DV']
    assert [(r['user_id'], r['amount']) for r in fee] == [(p['tech2'].id, 30000)]   # 4% × 500.000 + 10.000, cho thợ sửa
    assert all(r['pct'] == 0 and not r['missing_rule'] for r in svc.draft(db, JAN) if r['source'] in ('NHAN_MAY', 'TRA_MAY'))


def test_one_trip_per_technician_customer_day(db, crew):
    p = crew;rule(db, p, 'THO', service_kind='CHUYEN_MAY', pct=0, fixed_amount=5000)
    workshop(db, p, 'DV1');workshop(db, p, 'DV2', brought='2027-01-03T09:05', returned='2027-01-10T15:01')
    workshop(db, p, 'DV3', customer='KTD-000002', brought='2027-01-03T10:00')           # khách khác: chuyến khác
    workshop(db, p, 'DV4', brought='2027-01-04T09:00', returned_by='tech2')              # ngày khác, thợ khác trả
    got = trip_rows(db);tech, tech2 = p['technician'].id, p['tech2'].id
    assert got == [('NHAN_MAY', 'DV1', tech, 5000, 'Chuyến nhận máy về xưởng · 2 máy'),
                   ('NHAN_MAY', 'DV3', tech, 5000, 'Chuyến nhận máy về xưởng'),
                   ('NHAN_MAY', 'DV4', tech, 5000, 'Chuyến nhận máy về xưởng'),
                   ('TRA_MAY', 'DV1', tech, 5000, 'Chuyến trả máy · 2 máy'),
                   ('TRA_MAY', 'DV3', tech, 5000, 'Chuyến trả máy'),
                   ('TRA_MAY', 'DV4', tech2, 5000, 'Chuyến trả máy')]


def test_counter_pickup_and_counter_intake(db, crew):
    p = crew;rule(db, p, 'THO', service_kind='CHUYEN_MAY', pct=0, fixed_amount=5000)
    workshop(db, p, 'DV1', action='counter_return')                                         # khách tới lấy: không có chuyến trả
    workshop(db, p, 'DV2', brought_by=None, counter=True, returned='2027-01-12T09:00')      # khách mang tới, thợ đi trả
    workshop(db, p, 'DV3', brought_by=None, returned='2027-01-13T09:00')                    # sửa tại chỗ thường: không phải chuyến
    workshop(db, p, 'DV4', brought_by='warehouse', brought='2027-01-05T09:00', returned='2027-01-14T09:00')  # không phải thợ mang về
    tech = p['technician'].id
    assert trip_rows(db) == [('NHAN_MAY', 'DV1', tech, 5000, 'Chuyến nhận máy về xưởng'),
                             ('TRA_MAY', 'DV2', tech, 5000, 'Chuyến trả máy')]


def test_pickup_counts_in_its_month_and_lock_keeps_it(db, crew):
    p = crew;rule(db, p, 'THO', service_kind='CHUYEN_MAY', pct=0, fixed_amount=5000)
    workshop(db, p, 'DV1', brought='2027-01-31T16:00', returned='2027-02-03T10:00')
    workshop(db, p, 'DV2', brought='2027-01-20T09:00', done=False)                         # máy còn ở xưởng
    assert [(r[0], r[1]) for r in trip_rows(db)] == [('NHAN_MAY', 'DV1'), ('NHAN_MAY', 'DV2')]
    svc.lock(db, p['director'], JAN)
    assert svc.month_total(db, p['technician'].id, JAN) == 10000
    assert [(r[0], r[1], r[3]) for r in trip_rows(db, FEB)] == [('TRA_MAY', 'DV1', 5000)]


def test_database_rejects_trip_line_without_ticket(db, crew):
    p = crew
    with pytest.raises(DBAPIError):
        db.execute(text("insert into commission_lines (month,user_id,source,base,pct,fixed_amount,paid_ratio,entitled,previous,amount,note,created_by)"
                        " values ('2027-01-01',:u,'TRA_MAY',0,0,1,1,1,0,1,'',:u)"), dict(u=p['technician'].id))
    db.rollback()
