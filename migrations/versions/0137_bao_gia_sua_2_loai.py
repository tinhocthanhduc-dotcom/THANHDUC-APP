"""Báo giá sửa chữa: bỏ 3 cấp (Nhẹ/Trung bình/Nặng), đổi sang 2 loại giá (TUẤN duyệt 23/12/2026).

repair_prices.level của gói sửa (GOI) thành LOẠI GIÁ: 1 = Tại cửa hàng (khách mang máy tới),
2 = Tận nơi (gồm công thợ, đi lại nội thành, nhận/trả máy, bảo hành tận nơi). Dịch vụ PHI theo model không đổi (level 1).

Chuyển giá đang có (anh chọn 23/12/2026):
- Giá tại cửa hàng = giá Cấp 2 cũ (không có Cấp 2 thì Cấp 1, rồi Cấp 3); bảo hành, giá chính hãng theo cấp đó.
- Giá tận nơi = giá cửa hàng cộng 50% (dưới 300.000), 40% (300.000–1.000.000), 30% (trên 1.000.000), làm tròn 10.000.
  Giá chính hãng tận nơi cộng cùng tỷ lệ.
- Gói có Cấp 3 cũ từ 1,5 lần Cấp 2 (ví dụ Sửa / Thay board) tách thêm gói "Thay …" riêng, giá lấy từ Cấp 3 cũ;
  phương án kỹ thuật và hiện tượng có Cấp 3 chép sang gói mới.
- Phạm vi, giờ chuẩn của gói lấy theo Cấp 2 cũ (gói tách lấy Cấp 3).
- Phiếu kiểm tra máy còn mở: loại giá theo luồng (khách mang tới quầy = cửa hàng, còn lại = tận nơi). Phiếu đã duyệt giá
  giữ đúng giá đã duyệt (ghi thành giá riêng phiếu) để khách đang chờ trả lời không bị đổi giá.
- Toàn bộ giá 3 cấp cũ và phạm vi/giờ chuẩn cất ở repair_3cap_archive.

Quay lại: downgrade về 0136 trả giá 3 cấp cũ từ bản cất, ngừng dùng gói "Thay …" đã tách (xóa nếu chưa dùng trên phiếu),
trả phạm vi/giờ chuẩn. Phiếu kiểm tra đã đổi loại giữ nguyên số cấp 1/2 (không đoán lại được cấp cũ).

Revision ID: 0137
Revises: 0136
"""
import json
import re
import unicodedata

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0137'
down_revision = '0136'
branch_labels = None
depends_on = None

CLOSED = ('HOAN_THANH', 'DA_DONG', 'KHONG_LAM_DUOC', 'DA_HUY')
KEEP_REASON = 'Giữ giá đã duyệt theo cấp cũ (trước khi đổi sang 2 loại giá).'


def _fold(value) -> str:
    s = unicodedata.normalize('NFD', str(value or ''))
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    return re.sub(r'\s+', ' ', s.replace('đ', 'd').replace('Đ', 'd').lower()).strip()


def tan_noi(price: int) -> int:
    """Giá tận nơi từ giá cửa hàng: +50% / +40% / +30% theo mức giá, làm tròn 10.000 (cùng công thức với app)."""
    pct = 50 if price < 300_000 else 40 if price <= 1_000_000 else 30
    return (price * (100 + pct) + 500_000) // 1_000_000 * 10_000


def tan_noi_genuine(genuine: int, base: int) -> int:
    pct = 50 if base < 300_000 else 40 if base <= 1_000_000 else 30
    return (genuine * (100 + pct) + 500_000) // 1_000_000 * 10_000


def _thay(name: str) -> str:
    f = _fold(name)
    for pre in ('sua chua ', 'sua '):
        if f.startswith(pre):
            rest = name.split(None, len(pre.split()))[-1]
            return ('Thay ' + rest)[:160]
    return (name + ' (thay mới)')[:160]


def upgrade() -> None:
    conn = op.get_bind()
    op.create_table('repair_3cap_archive',
                    sa.Column('id', sa.BigInteger(), primary_key=True),
                    sa.Column('kind', sa.String(8), nullable=False),
                    sa.Column('data', postgresql.JSONB(), nullable=False),
                    sa.Column('archived_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    conn.execute(sa.text("insert into repair_3cap_archive(kind, data) select 'PRICE', to_jsonb(rp) from repair_prices rp "
                         "join price_services s on s.id = rp.service_id where s.kind = 'GOI' order by rp.id"))
    conn.execute(sa.text("insert into repair_3cap_archive(kind, data) select 'SERVICE', jsonb_build_object('id', id, "
                         "'scope_1', scope_1, 'scope_2', scope_2, 'scope_3', scope_3, 'hours_1', hours_1, 'hours_2', hours_2, "
                         "'hours_3', hours_3) from price_services where kind = 'GOI' order by id"))
    conn.execute(sa.text("insert into repair_3cap_archive(kind, data) select 'SYMPTOM', jsonb_build_object('id', id, "
                         "'level_min', level_min, 'level_max', level_max) from repair_symptoms order by id"))
    op.drop_constraint('ck_repair_prices_level', 'repair_prices', type_='check')

    services = conn.execute(sa.text(
        "select id, name, customer_name, description, technical_note, unit, active, sort, scope_1, scope_2, scope_3, "
        "hours_1, hours_2, hours_3, updated_by from price_services where kind = 'GOI' order by id")).mappings().all()
    taken = {s['name'].lower() for s in conn.execute(sa.text("select name from price_services where kind = 'GOI'")).mappings()}
    prices = conn.execute(sa.text(
        "select rp.service_id, rp.group_id, rp.model_id, rp.level, rp.price, rp.price_genuine, rp.warranty_months, rp.updated_by "
        "from repair_prices rp join price_services s on s.id = rp.service_id where s.kind = 'GOI'")).mappings().all()
    table = {}
    for r in prices:
        table.setdefault(r['service_id'], {}).setdefault((r['group_id'], r['model_id']), {})[r['level']] = r

    new_rows = []  # (service_id, group_id, model_id, base row)
    for s in services:
        targets = table.get(s['id'], {})
        split = any(3 in lv and 2 in lv and lv[3]['price'] * 2 >= lv[2]['price'] * 3 for lv in targets.values())
        for (gid, mid), lv in targets.items():
            base = lv.get(2) or lv.get(1) or (None if split else lv.get(3))
            if base is not None:
                new_rows.append((s['id'], gid, mid, base))
        if not split:
            continue
        name = _thay(s['name'])
        if name.lower() in taken:
            name = (name + ' (mức nặng)')[:160]
        taken.add(name.lower())
        cname = _thay(s['customer_name'])[:200] if _fold(s['customer_name']).startswith('sua ') else ''
        scope = s['scope_3'] or s['scope_2'] or s['scope_1'] or ''
        hours = s['hours_3'] if s['hours_3'] else s['hours_2']
        new_id = conn.execute(sa.text(
            "insert into price_services(kind, name, customer_name, description, technical_note, unit, price, warranty_months, "
            "scope_1, scope_2, scope_3, hours_1, hours_2, hours_3, active, sort, is_fee, by_model, search_text, version, "
            "updated_by, updated_at) values ('GOI', :name, :cname, :descr, :tech, :unit, 0, 0, :scope, :scope, '', :hours, :hours, 0, "
            ":active, :sort, false, false, :search, 1, :by, now()) returning id"),
            dict(name=name, cname=cname, descr=s['description'], tech=s['technical_note'], unit=s['unit'], scope=scope, hours=hours,
                 active=s['active'], sort=s['sort'], search=_fold(f"{name} {cname}"), by=s['updated_by'])).scalar()
        conn.execute(sa.text("insert into repair_options(service_id, name, part_hint, is_main, sort) "
                             "select :new, name, part_hint, is_main, sort from repair_options where service_id = :old order by sort, id"),
                     dict(new=new_id, old=s['id']))
        conn.execute(sa.text("insert into repair_symptoms(name, service_id, group_id, level_min, level_max, note, active, search_text) "
                             "select name, :new, group_id, 1, 2, note, active, search_text from repair_symptoms "
                             "where service_id = :old and level_max = 3 order by id"), dict(new=new_id, old=s['id']))
        for (gid, mid), lv in targets.items():
            if 3 in lv:
                new_rows.append((new_id, gid, mid, lv[3]))
        conn.execute(sa.text("insert into repair_3cap_archive(kind, data) values ('SPLIT', cast(:d as jsonb))"),
                     dict(d=json.dumps(dict(from_id=s['id'], to_id=new_id, name=name))))

    goi_ids = [s['id'] for s in services]
    if goi_ids:
        conn.execute(sa.text("delete from repair_prices where service_id = any(:ids)"), dict(ids=goi_ids))
    for sid, gid, mid, b in new_rows:
        price, genuine = b['price'], b['price_genuine']
        for level, p, g in ((1, price, genuine), (2, tan_noi(price), tan_noi_genuine(genuine, price) if genuine else None)):
            conn.execute(sa.text(
                "insert into repair_prices(service_id, group_id, model_id, level, price, price_genuine, warranty_months, updated_by, updated_at) "
                "values (:sid, :gid, :mid, :lv, :p, :g, :w, :by, now())"),
                dict(sid=sid, gid=gid, mid=mid, lv=level, p=p, g=g, w=b['warranty_months'], by=b['updated_by']))
    conn.execute(sa.text(
        "update price_services set scope_1 = coalesce(nullif(scope_2, ''), scope_1), scope_2 = coalesce(nullif(scope_2, ''), scope_1), "
        "scope_3 = '', hours_1 = case when hours_2 > 0 then hours_2 else hours_1 end, "
        "hours_2 = case when hours_2 > 0 then hours_2 else hours_1 end, hours_3 = 0, version = version + 1 "
        "where kind = 'GOI' and id = any(:ids)"), dict(ids=goi_ids or [0]))
    conn.execute(sa.text("update repair_symptoms set level_min = 1, level_max = 2"))
    op.create_check_constraint('ck_repair_prices_level', 'repair_prices', 'level between 1 and 2')

    # Phiếu kiểm tra máy còn mở: loại giá theo luồng; đã duyệt giá thì giữ đúng giá đã duyệt (giá riêng phiếu).
    rows = conn.execute(sa.text(
        "select i.ticket_id, t.counter_intake, i.applied_at, i.applied_lines from repair_inspections i "
        "join service_tickets t on t.id = i.ticket_id where t.status <> all(:closed)"), dict(closed=list(CLOSED))).mappings().all()
    for r in rows:
        loai = 1 if r['counter_intake'] else 2
        if r['applied_at'] is not None:
            lines = {d: p for d, p in conn.execute(sa.text(
                "select description, unit_price from service_lines where ticket_id = :t and kind = 'PHI' and stock_doc_id is null"),
                dict(t=r['ticket_id'])).all()}
            items = conn.execute(sa.text("select id, custom_price from repair_inspection_items where ticket_id = :t order by sort, id"),
                                 dict(t=r['ticket_id'])).mappings().all()
            applied = list(r['applied_lines'] or [])
            for idx, it in enumerate(items):
                desc = applied[idx] if idx < len(applied) else None
                if it['custom_price'] is None and desc in lines and lines[desc] > 0:
                    conn.execute(sa.text("update repair_inspection_items set custom_price = :p, custom_reason = :why, custom_gross = null "
                                         "where id = :id"), dict(p=lines[desc], why=KEEP_REASON, id=it['id']))
        conn.execute(sa.text("update repair_inspection_items set level = :l, level_auto = :l, level_reason = '' where ticket_id = :t"),
                     dict(l=loai, t=r['ticket_id']))
        conn.execute(sa.text("update repair_inspections set version = version + 1 where ticket_id = :t"), dict(t=r['ticket_id']))


def downgrade() -> None:
    conn = op.get_bind()
    op.drop_constraint('ck_repair_prices_level', 'repair_prices', type_='check')
    splits = [json.loads(x) if isinstance(x, str) else x for x in conn.execute(sa.text(
        "select data from repair_3cap_archive where kind = 'SPLIT'")).scalars()]
    goi_ids = list(conn.execute(sa.text("select id from price_services where kind = 'GOI'")).scalars())
    if goi_ids:
        conn.execute(sa.text("delete from repair_prices where service_id = any(:ids)"), dict(ids=goi_ids))
    conn.execute(sa.text(
        "insert into repair_prices(service_id, group_id, model_id, level, price, price_genuine, warranty_months, updated_by, updated_at) "
        "select (data->>'service_id')::int, (data->>'group_id')::int, (data->>'model_id')::int, (data->>'level')::int, "
        "(data->>'price')::bigint, (data->>'price_genuine')::bigint, (data->>'warranty_months')::int, (data->>'updated_by')::int, now() "
        "from repair_3cap_archive a where kind = 'PRICE' and exists (select 1 from price_services s where s.id = (a.data->>'service_id')::int) "
        "and (a.data->>'model_id' is null or exists (select 1 from repair_models m where m.id = (a.data->>'model_id')::int)) order by id"))
    conn.execute(sa.text(
        "update price_services s set scope_1 = a.data->>'scope_1', scope_2 = a.data->>'scope_2', scope_3 = a.data->>'scope_3', "
        "hours_1 = (a.data->>'hours_1')::numeric, hours_2 = (a.data->>'hours_2')::numeric, hours_3 = (a.data->>'hours_3')::numeric, "
        "version = s.version + 1 from repair_3cap_archive a where a.kind = 'SERVICE' and s.id = (a.data->>'id')::int"))
    for sp in splits:
        used = conn.execute(sa.text("select count(*) from repair_inspection_items where service_id = :id"), dict(id=sp['to_id'])).scalar()
        if used:
            conn.execute(sa.text("update price_services set active = false, version = version + 1 where id = :id"), dict(id=sp['to_id']))
        else:
            conn.execute(sa.text("delete from repair_symptoms where service_id = :id"), dict(id=sp['to_id']))
            conn.execute(sa.text("delete from repair_options where service_id = :id"), dict(id=sp['to_id']))
            conn.execute(sa.text("delete from price_services where id = :id"), dict(id=sp['to_id']))
    conn.execute(sa.text("update repair_symptoms r set level_min = (a.data->>'level_min')::int, level_max = (a.data->>'level_max')::int "
                         "from repair_3cap_archive a where a.kind = 'SYMPTOM' and r.id = (a.data->>'id')::int"))
    op.create_check_constraint('ck_repair_prices_level', 'repair_prices', 'level between 1 and 3')
    op.drop_table('repair_3cap_archive')
