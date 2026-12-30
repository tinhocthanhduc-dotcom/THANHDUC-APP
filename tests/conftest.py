"""Test chạy trên PostgreSQL thật. Đặt TD_TEST_DATABASE_URL tới một database rỗng dành riêng cho test."""
import os
import tempfile

import pytest
from alembic import command
from alembic.config import Config
from web_forms import FormClient
from sqlalchemy import create_engine, text

TEST_URL = os.environ.get("TD_TEST_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/thanhduc_test")
# Bộ test xóa sạch database (drop schema). Chặn cứng nếu tên database không có chữ "test",
# để không bao giờ chạy nhầm vào database thật dù người hay agent đặt sai biến.
_DB_NAME = TEST_URL.rsplit("/", 1)[-1].split("?", 1)[0]
if "test" not in _DB_NAME.lower():
    raise SystemExit(f"DỪNG: TD_TEST_DATABASE_URL trỏ vào database '{_DB_NAME}' — tên không có chữ 'test'. "
                     "Bộ test sẽ xóa sạch database này nên không chạy.")
os.environ["TD_DATABASE_URL"] = TEST_URL
os.environ["TD_PUSH_LOOP"] = "false"
os.environ["TD_SECRET_KEY"] = "test-secret-key-at-least-32-bytes-long"
os.environ["TD_FILES_DIR"] = tempfile.mkdtemp(prefix="td-files-")

from app.config import get_settings  # noqa: E402
from app.db import get_session, reset_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402

TABLES = "web_requests, web_form_config, company_document_files, company_documents, one_outbox, one_lane, one_tombstones, one_rate_hits, zns_blocks, zns_messages, zns_batches, zalo_oa_config, awai_requests, awai_user_links, contract_quotes, repair_quote_versions, repair_quote_groups, repair_inspection_items, repair_inspections, quick_quotes, repair_symptoms, repair_options, repair_prices, price_services, repair_models, approval_limits, pl_adjustments, pl_settings, zalo_messages, zalo_chats, ai_actions, dot_requests, dot_permissions, ai_keys, production_order_lines, production_orders, notification_reads, push_subscriptions, push_keys, salary_advances, payroll_lines, payroll_months, payroll_inputs, commission_lines, commission_months, commission_rules, kpi_targets, attendance_punches, attendance_requests, attendance_holidays, attendance_month_locks, employee_salary_versions, employee_pay, employees, pending_item_moves, pending_dispositions, pending_items, technician_return_lines, technician_returns, service_recovered_parts, service_visits, service_expenses, sales_return_lines, sales_returns, sales_refunds, sales_delivery_attempts, sales_delivery_serials, sales_delivery_lines, sales_deliveries, stock_reservations, form_submissions, equipment_custody, part_requests, daily_digests, purchase_return_lines, purchase_returns, supplier_payments, supplier_opening_debts, purchase_receipt_lines, purchase_receipts, purchase_order_lines, purchase_orders, cash_corrections, day_closings, fund_ledger, fund_balances, cash_docs, finance_mappings, cash_categories, funds, sales_receipts, customer_opening_debts, sales_order_lines, sales_orders, quote_lines, quotes, attachments, equipment, customer_sites, service_steps, service_tickets, stock_min_levels, stock_ledger, stock_balances, stock_doc_lines, stock_docs, audit_log, customer_phones, customer_contacts, customers, product_groups, products, suppliers, warehouses, users, doc_counters"
PASSWORD = "matkhau-test-123"


@pytest.fixture(scope="session")
def engine():
    get_settings.cache_clear()
    reset_engine()
    eng = create_engine(TEST_URL)
    with eng.begin() as conn:
        conn.execute(text("drop schema public cascade; create schema public"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    cfg.attributes["database_url"] = TEST_URL
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean(engine):
    with engine.begin() as conn:
        conn.execute(text("alter table audit_log disable trigger audit_log_readonly"))
        conn.execute(text(f"truncate {TABLES} restart identity cascade"))
        conn.execute(text("alter table audit_log enable trigger audit_log_readonly"))
        conn.execute(text("alter sequence ktd_seq restart with 1"))
        conn.execute(text("alter sequence ncc_seq restart with 1"))
        # Các dòng cấu hình cố định do migration tạo, phục hồi sau mỗi lần truncate.
        conn.execute(text("insert into pl_settings (key, amount) values ('LUONG_GIAM_DOC', 45000000)"))
        conn.execute(text("insert into finance_mappings (key, version) values "
                          "('THU_TIEN_MAT',1),('THU_CHUYEN_KHOAN',1),"
                          "('DANH_MUC_BAN_HANG',1),('DANH_MUC_DICH_VU',1),('DANH_MUC_MUA_HANG',1),('DANH_MUC_HOAN_TIEN_BAN',1),('DANH_MUC_LUONG',1),('DANH_MUC_CHI_PHI_THO',1)"))
    from app import vat
    vat.clear()  # Thuế VAT mặc định đệm theo tiến trình: mỗi test bắt đầu lại 8%
    vat.current()  # nạp đệm trước, để test đếm câu truy vấn không tính lần đọc này
    yield


@pytest.fixture
def db(engine):
    gen = get_session()
    session = next(gen)
    yield session
    session.close()


@pytest.fixture
def client(engine):
    with FormClient(app) as c:
        yield c


TEST_KHO = ("K58", "K145", "K59", "58", "145", "CU", "NEW", "KHO-T", "K00", "K01", "K998", "K997")


@pytest.fixture
def make_user(db):
    def _make(username: str, *roles: str, warehouse_codes=None) -> User:
        # TUẤN 24/12/2026: thủ kho chỉ làm trên kho phụ trách. Thủ kho mẫu phụ trách mọi kho công ty dùng trong test;
        # test về phân quyền kho truyền warehouse_codes riêng.
        if warehouse_codes is None:
            warehouse_codes = list(TEST_KHO) if "warehouse" in roles else []
        u = User(username=username, full_name=username.title(), password_hash=hash_password(PASSWORD), roles=list(roles),
                 warehouse_codes=list(warehouse_codes))
        db.add(u)
        db.commit()
        return u

    return _make


@pytest.fixture
def login(client, make_user):
    def _login(username: str, *roles: str) -> dict:
        make_user(username, *roles)
        r = client.post("/auth/login", data={"username": username, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    return _login


@pytest.fixture
def configured_finance(db,make_user):
    """T3: chỉ fixture cần xác nhận BT mới ghép, không tự cấu hình ở production."""
    from app import finance_catalogs,finance_mappings
    from app.models import Fund,CashCategory
    from app.schemas import FundIn,CashCategoryIn
    director=make_user('mapping.setup','director')
    for code,kind,account in [('QUY-TM','TIEN_MAT',''),('TK-ACB','NGAN_HANG','123456789')]:
        finance_catalogs.create(db,director,Fund,FundIn(code=code,name=code,kind=kind,account_no=account))
    for code in ('THU-BH','THU-DV'):
        finance_catalogs.create(db,director,CashCategory,CashCategoryIn(code=code,name=code,direction='THU'))
    for key,target in [('THU_TIEN_MAT','QUY-TM'),('THU_CHUYEN_KHOAN','TK-ACB'),
                       ('DANH_MUC_BAN_HANG','THU-BH'),('DANH_MUC_DICH_VU','THU-DV')]:
        finance_mappings.set_mapping(db,director,key,version=1,
            **({'fund_code':target} if key.startswith('THU_') else {'category_code':target}))
    return director


def pytest_collection_modifyitems(config, items):
    """CI chia bộ test thành nhiều phần chạy song song: TD_TEST_SHARD="1/5" chạy phần 1 trong 5.
    Chia xen kẽ theo thứ tự thu thập nên các phần có thời gian gần bằng nhau; không đặt biến thì chạy hết."""
    shard = os.environ.get("TD_TEST_SHARD")
    if not shard:
        return
    index, total = (int(x) for x in shard.split("/"))
    keep, skip = [], []
    for i, item in enumerate(items):
        (keep if i % total == index - 1 else skip).append(item)
    config.hook.pytest_deselected(items=skip)
    items[:] = keep


@pytest.fixture(scope='session')
def chromium():
    """Một Chromium (playwright) cho mọi file test_e2e_*.py; khai báo ở đây để hai file không mở hai playwright cùng lúc."""
    sync_api = pytest.importorskip('playwright.sync_api')
    with sync_api.sync_playwright() as pw:
        exe = os.environ.get('TD_E2E_CHROMIUM')
        browser = pw.chromium.launch(**({'executable_path': exe} if exe else {}))
        yield browser
        browser.close()
