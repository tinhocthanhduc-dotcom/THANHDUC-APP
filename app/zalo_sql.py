"""Phân tích sâu (TUẤN duyệt 27/12/2026, Q1): giám đốc hỏi Trợ lý Zalo trên máy Z2, AI tự viết SQL CHỈ ĐỌC.

An toàn:
- Một câu SELECT/WITH duy nhất, chạy trong giao dịch READ ONLY, giới hạn 8 giây, tối đa 200 dòng, luôn rollback.
- Không cho tên schema (public., pg_catalog...), hàm hệ thống, hàm chạy câu SQL khác, đọc file.
- Bảng có cột mật khẩu, khóa, mã bí mật: AI chỉ thấy bản che (CTE cùng tên che bảng thật, bỏ các cột đó).
- Không bao giờ ghi: tiền, kho, công nợ đi qua tầng nghiệp vụ như cũ. Câu SQL nằm trong nhật ký Trợ lý Zalo.
"""
import re
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import text

from .models import Base

MAX_ROWS = 200
MAX_CHARS = 12000
TIMEOUT_MS = 8000
SECRET_COLUMNS = {'password_hash', 'token_version', 'key_hash', 'token_hash', 'secret_enc', 'public_key', 'token', 'body_hash'}
BANNED = re.compile(
    r'(;\s*\S)|\b(pg_\w+|current_setting|set_config|dblink\w*|lo_\w+|query_to_xml\w*|table_to_xml\w*|cursor_to_xml\w*|'
    r'database_to_xml\w*|schema_to_xml\w*|xpath\w*|copy|execute|prepare|do|call|vacuum|analyze|listen|notify|lock|'
    r'into|insert|update|delete|merge|truncate|alter|create|drop|grant|revoke|set|reset|begin|commit|rollback|savepoint)\b|'
    r'\b(public|information_schema|pg_catalog|pg_temp|pg_toast)\s*"?\s*\.', re.I)
RULE = """- Phân tích sâu (chỉ giám đốc): câu hỏi các công cụ khác không trả lời được thì xem_bang rồi truy_van_sql (PostgreSQL, chỉ đọc).
  Tiền là số nguyên VNĐ. Bảng có cột is_test thì thêm is_test = false. Có cột status thì loại chứng từ đã hủy nếu hợp ý câu hỏi.
  Ghi rõ "số lấy từ truy vấn trực tiếp" và kỳ đã lọc. Truy vấn lỗi thì đọc lỗi, sửa một lần; vẫn lỗi thì nói chưa tra được.
"""
ABILITY = 'phân tích sâu bằng truy vấn chỉ đọc'


def _tables() -> dict:
    return {t.name: t for t in Base.metadata.sorted_tables}


def _hidden(table) -> list[str]:
    return [c.name for c in table.columns if c.name in SECRET_COLUMNS]


def tables(name: str = '') -> dict:
    """Không tên: danh sách bảng + dòng mô tả. Có tên: cột + kiểu (đã bỏ cột bí mật)."""
    all_ = _tables()
    name = str(name or '').strip().lower()
    if not name:
        out = []
        for t, table in all_.items():
            cls = next((m.class_ for m in Base.registry.mappers if m.local_table is table), None)
            doc = ' '.join(((cls.__doc__ or '') if cls else '').split())[:90]
            out.append(f'{t}: {doc}' if doc else t)
        return dict(bang=out, goi_y='Gọi xem_bang với ten_bang để xem cột trước khi viết SQL.')
    table = all_.get(name)
    if table is None:
        near = [t for t in all_ if name.replace('_', '') in t.replace('_', '')][:10]
        return dict(loi=f'Không có bảng {name}.', bang_gan_giong=near)
    cols = []
    for c in table.columns:
        if c.name in SECRET_COLUMNS:
            continue
        fk = next(iter(c.foreign_keys), None)
        cols.append(f'{c.name} {c.type}' + (f' → {fk.target_fullname}' if fk is not None else '') + (' (khóa chính)' if c.primary_key else ''))
    return dict(bang=name, cot=cols)


def _shadow(sql: str) -> str:
    """CTE cùng tên che các bảng có cột bí mật mà câu SQL nhắc tới."""
    parts = []
    for name, table in _tables().items():
        hidden = _hidden(table)
        if hidden and re.search(rf'\b{re.escape(name)}\b', sql, re.I):
            cols = ', '.join(f'"{c.name}"' for c in table.columns if c.name not in SECRET_COLUMNS)
            parts.append(f'"{name}" AS (SELECT {cols} FROM public."{name}")')
    if not parts:
        return sql
    m = re.match(r'\s*with\s+(recursive\s+)?', sql, re.I)
    if m:
        return f"WITH {m.group(1) or ''}{', '.join(parts)}, {sql[m.end():]}"
    return f"WITH {', '.join(parts)} {sql}"


def check(sql: str) -> str:
    """Trả câu đã sạch hoặc ném ValueError (lời báo tiếng Việt cho AI)."""
    sql = str(sql or '').strip().rstrip(';').strip()
    if not sql:
        raise ValueError('Thiếu câu SQL.')
    if len(sql) > 6000:
        raise ValueError('Câu SQL quá dài (tối đa 6.000 ký tự).')
    if not re.match(r'(select|with)\b', sql, re.I):
        raise ValueError('Chỉ được câu SELECT hoặc WITH ... SELECT.')
    plain = re.sub(r"'(?:[^']|'')*'", "''", sql)  # bỏ chuỗi trong nháy đơn trước khi soát từ khóa
    if '--' in plain or '/*' in plain:
        raise ValueError('Không dùng chú thích trong câu SQL.')
    bad = BANNED.search(plain)
    if bad:
        raise ValueError(f'Không được dùng "{bad.group(0).strip()[:40]}" (chỉ đọc, không tên schema, không hàm hệ thống).')
    for c in SECRET_COLUMNS:
        if re.search(rf'\b{c}\b', plain, re.I):
            raise ValueError(f'Cột {c} là thông tin bảo mật, không truy vấn được.')
    return sql


def _cell(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)[:300]


def run(session, sql: str) -> dict:
    try:
        sql = check(sql)
    except ValueError as exc:
        return dict(loi=str(exc))
    with session.get_bind().connect() as conn:
        conn = conn.execution_options(postgresql_readonly=True)
        trans = conn.begin()
        try:
            conn.execute(text(f"SET LOCAL statement_timeout = '{TIMEOUT_MS}'"))
            result = conn.execute(text(_shadow(sql)))
            cols = [c for c in result.keys()]
            rows = result.fetchmany(MAX_ROWS + 1)
        except Exception as exc:  # noqa: BLE001 - lỗi SQL trả cho AI tự sửa, không làm hỏng lượt
            msg = str(getattr(exc, 'orig', exc)).split('\n')[0][:300]
            return dict(loi=f'Truy vấn lỗi: {msg}')
        finally:
            trans.rollback()
    keep = [i for i, c in enumerate(cols) if c not in SECRET_COLUMNS]
    out = [[_cell(r[i]) for i in keep] for r in rows[:MAX_ROWS]]
    data = dict(cot=[cols[i] for i in keep], dong=out, so_dong=len(out), con_nua=len(rows) > MAX_ROWS)
    while len(str(data['dong'])) > MAX_CHARS and data['dong']:
        data['dong'] = data['dong'][:len(data['dong']) // 2]
        data['con_nua'] = True
    return data


T_TABLES = dict(type='function', function=dict(
    name='xem_bang', description='Xem danh sách bảng của app (không ten_bang) hoặc các cột của một bảng, để viết SQL đúng.',
    parameters=dict(type='object', additionalProperties=False, properties=dict(
        ten_bang=dict(type='string', description='Tên bảng, ví dụ sales_orders. Bỏ trống để xem danh sách bảng.')))))
T_SQL = dict(type='function', function=dict(
    name='truy_van_sql', description='Chạy MỘT câu SELECT PostgreSQL chỉ đọc trên dữ liệu app (tối đa 200 dòng, 8 giây). '
    'Không ghi được gì. Viết tên bảng không kèm schema. Tự GROUP BY / SUM để kết quả gọn.',
    parameters=dict(type='object', required=['sql', 'muc_dich'], additionalProperties=False, properties=dict(
        sql=dict(type='string', description='Một câu SELECT hoặc WITH ... SELECT, không dấu ; ở giữa, không chú thích.'),
        muc_dich=dict(type='string', description='Câu này để tính gì, một dòng tiếng Việt.')))))


def enabled(user, engine: str) -> bool:
    return user is not None and 'director' in (user.roles or []) and engine != 'api'


def build(session):
    return [T_TABLES, T_SQL], dict(xem_bang=lambda a: tables(a.get('ten_bang')), truy_van_sql=lambda a: run(session, a.get('sql')))
