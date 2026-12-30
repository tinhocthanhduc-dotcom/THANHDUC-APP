"""Lược đồ dữ liệu chung. Mọi thay đổi cấu trúc phải đi kèm một file trong migrations/versions."""
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

ROLES = ("sales", "reception", "dispatcher", "warehouse", "technician", "finance", "director", "admin")


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint('main_user_id is null or main_user_id <> id', name='ck_users_main_not_self'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(200))
    roles: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    phone: Mapped[str] = mapped_column(Text, default='', server_default='')
    token_version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Kho phụ trách: chỉ lọc Việc của tôi/chuông của thủ kho, không chặn quyền. Rỗng = mọi kho.
    warehouse_codes: Mapped[list[str]] = mapped_column(ARRAY(String(16)), default=list, server_default='{}')
    # Tài khoản phụ của cùng một người (TUẤN 08/12/2026, ví dụ Thạnh_KT → Thạnh): KPI, hoa hồng, bảng lương gộp về tài khoản chính.
    main_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_users_main_user_id'))


class Customer(Base):
    """Khách hàng dùng chung cho Sales, CARE, Finance, Điều phối. Mã KTD-000001."""

    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("kind in ('CA_NHAN','CONG_TY')", name="ck_customers_kind"),
        CheckConstraint("status in ('DANG_DUNG','NGUNG','DA_GOP')", name="ck_customers_status"),
        CheckConstraint("credit_limit >= 0", name="ck_customers_credit_limit"),
        CheckConstraint("due_days between 0 and 180", name="ck_customers_due_days"),
        CheckConstraint("(status = 'DA_GOP') = (merged_into is not null)", name="ck_customers_merge"),
        # MST là duy nhất trong số khách đang dùng.
        Index("uq_customers_tax", "tax_code", unique=True, postgresql_where="tax_code <> '' and status <> 'DA_GOP'"),
        Index("ix_customers_search", "search_text", postgresql_using="gin", postgresql_ops={"search_text": "gin_trgm_ops"}),
        Index("ix_customers_updated_at", "updated_at", "code"),  # 0126 cổng ONE đọc tăng dần
        # 0146 Chỉ một khách "Khách lẻ" chung của hệ thống.
        Index("uq_customers_walk_in", "is_walk_in", unique=True, postgresql_where=text("is_walk_in")),
    )

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="CA_NHAN")
    name: Mapped[str] = mapped_column(String(300))
    tax_code: Mapped[str] = mapped_column(String(14), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    allow_debt: Mapped[bool] = mapped_column(Boolean, default=False)
    # Khách sỉ (TUẤN duyệt 29/12/2026): chỉ giám đốc tích; đơn dưới giá vốn tự ghi lý do "Khách sỉ".
    is_wholesale: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    # Khách lẻ chung (TUẤN duyệt 29/12/2026): một bản ghi hệ thống cho khách vãng lai không lấy tên; chỉ bán Tại quầy + Trả ngay.
    is_walk_in: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    credit_limit: Mapped[int] = mapped_column(BigInteger, default=0)
    # Số ngày nợ mặc định khi khách được nợ (TUẤN 11/11/2026): đơn bán tự điền, hạn phiếu dịch vụ / nợ đầu kỳ theo số này.
    due_days: Mapped[int] = mapped_column(Integer, default=30, server_default=text('30'))
    status: Mapped[str] = mapped_column(String(16), default="DANG_DUNG")
    merged_into: Mapped[str | None] = mapped_column(ForeignKey("customers.code"), nullable=True)
    old_codes: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)
    search_text: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    phones: Mapped[list["CustomerPhone"]] = relationship(
        back_populates="customer", cascade="all, delete-orphan", order_by="CustomerPhone.phone"
    )
    contacts: Mapped[list["CustomerContact"]] = relationship(
        back_populates="customer", cascade="all, delete-orphan", order_by="CustomerContact.id"
    )

    __mapper_args__ = {"version_id_col": version}


class CustomerPhone(Base):
    __tablename__ = "customer_phones"

    customer_code: Mapped[str] = mapped_column(ForeignKey("customers.code", ondelete="CASCADE"), primary_key=True)
    phone: Mapped[str] = mapped_column(String(11), primary_key=True, index=True)
    # True khi số này chỉ là của người liên hệ, không phải số chính của khách.
    is_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    # 0126: trigger đặt giờ sửa và kéo updated_at của khách (cổng ONE).
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    customer: Mapped[Customer] = relationship(back_populates="phones")


class CustomerContact(Base):
    __tablename__ = "customer_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey("customers.code", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    phones: Mapped[list[str]] = mapped_column(ARRAY(String(11)), default=list)
    note: Mapped[str] = mapped_column(Text, default="")
    customer: Mapped[Customer] = relationship(back_populates="contacts")


class CustomerNotDuplicate(Base):
    """B7 Dọn khách (TUẤN duyệt mẫu 09/12/2026): cặp khách đã xếp "Không phải trùng", nhóm gợi ý không hiện lại. code_a < code_b."""

    __tablename__ = "customer_not_duplicates"
    __table_args__ = (
        UniqueConstraint("code_a", "code_b", name="uq_customer_not_duplicates_pair"),
        CheckConstraint("code_a < code_b", name="ck_customer_not_duplicates_order"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_a: Mapped[str] = mapped_column(ForeignKey("customers.code", name="fk_customer_not_duplicates_a"))
    code_b: Mapped[str] = mapped_column(ForeignKey("customers.code", name="fk_customer_not_duplicates_b"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_customer_not_duplicates_user"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Product(Base):
    """Danh mục hàng theo mã TD (TD-0001), dùng chung cho Kho, Sales, CARE."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint('warranty_months between 0 and 60', name='ck_products_warranty_months'),
        CheckConstraint("code ~ '^TD-[0-9]{4,}$' or code = 'MAY-CU-CARE'", name="ck_products_code"),
        CheckConstraint("sale_price >= 0", name="ck_products_price"),
        CheckConstraint("wholesale_price >= 0", name="ck_products_wholesale_price"),
        Index("ix_products_search", "search_text", postgresql_using="gin", postgresql_ops={"search_text": "gin_trgm_ops"}),
        Index("ix_products_updated_at", "updated_at", "code"),  # 0126 cổng ONE đọc tăng dần
    )

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    group_name: Mapped[str] = mapped_column(String(100), default="")
    unit: Mapped[str] = mapped_column(String(32), default="cái")
    warranty_months: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    # Theo dõi serial từng cái (máy in): bắt serial khi giao/nhận kho sản xuất, mỗi serial một Thiết bị. Hộp mực có bảo hành nhưng không serial.
    track_serial: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    sale_price: Mapped[int] = mapped_column(BigInteger, default=0)
    # Giá sỉ một mức, chưa VAT (TUẤN duyệt 29/12/2026, migration 0148): 0 = chưa có, khách sỉ mua theo giá lẻ.
    wholesale_price: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text('0'))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)
    search_text: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __mapper_args__ = {"version_id_col": version}


class ProductGroup(Base):
    """Danh mục nhóm hàng. products.group_name giữ đúng tên nhóm để lọc nhanh; đổi tên nhóm thì đổi luôn trên mã hàng."""

    __tablename__ = "product_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """Nhật ký: ai sửa gì, lúc nào, trước và sau. Không sửa, không xóa."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(Text, default="")


class DocCounter(Base):
    """Bộ đếm số chứng từ theo loại và năm: PN-26-00001. Chỉ app/doc_numbers.py ghi vào bảng này."""

    __tablename__ = "doc_counters"
    __table_args__ = (CheckConstraint("last >= 0", name="ck_doc_counters_last"),)

    prefix: Mapped[str] = mapped_column(String(4), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last: Mapped[int] = mapped_column(Integer, default=0)


class Warehouse(Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        CheckConstraint("(kind in ('KHO','LOI') and holder_id is null) or (kind = 'THO' and holder_id is not null)", name="ck_warehouses_holder"),
        CheckConstraint("not supplier_hold or kind='LOI'", name='ck_warehouses_supplier_hold'),
        CheckConstraint("not recovered_only or kind='LOI'", name='ck_warehouses_recovered_only'),
        Index("uq_warehouses_active_holder", "holder_id", unique=True, postgresql_where="kind = 'THO' and active"),
    )

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    address: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    kind: Mapped[str] = mapped_column(String(3), default="KHO", server_default="KHO")
    holder_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    supplier_hold: Mapped[bool] = mapped_column(Boolean,default=False,server_default=text('false'))
    recovered_only: Mapped[bool] = mapped_column(Boolean,default=False,server_default=text('false'))
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {"version_id_col": version}


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        Index("uq_suppliers_tax", "tax_code", unique=True, postgresql_where="tax_code <> ''"),
        Index("ix_suppliers_search", "search_text", postgresql_using="gin", postgresql_ops={"search_text": "gin_trgm_ops"}),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    tax_code: Mapped[str] = mapped_column(String(14), default="")
    phones: Mapped[list[str]] = mapped_column(ARRAY(String(11)), default=list)
    address: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    search_text: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {"version_id_col": version}


class StockDoc(Base):
    """Phiếu kho; K3 chỉ lập, sửa và hủy nháp, chưa ghi sổ."""

    __tablename__ = "stock_docs"
    __table_args__ = (
        CheckConstraint("kind in ('PN','PX','CK','KK')", name="ck_stock_docs_kind"),
        CheckConstraint("status in ('NHAP','DA_GHI','DA_HUY')", name="ck_stock_docs_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(2))
    warehouse_code: Mapped[str] = mapped_column(ForeignKey("warehouses.code"))
    to_warehouse_code: Mapped[str | None] = mapped_column(ForeignKey("warehouses.code"))
    doc_date: Mapped[date] = mapped_column(Date)
    supplier_code: Mapped[str | None] = mapped_column(ForeignKey("suppliers.code"))
    customer_code: Mapped[str | None] = mapped_column(ForeignKey("customers.code"))
    reason: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    source_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(8), default="NHAP")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    posted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)

    lines: Mapped[list["StockDocLine"]] = relationship(
        back_populates="doc", cascade="all, delete-orphan", order_by="StockDocLine.line_no"
    )

    __mapper_args__ = {"version_id_col": version}


class StockDocLine(Base):
    __tablename__ = "stock_doc_lines"
    __table_args__ = (
        UniqueConstraint("doc_id", "line_no", name="uq_stock_doc_lines_no"),
        CheckConstraint("qty >= 0", name="ck_stock_doc_lines_qty"),
        CheckConstraint("unit_cost >= 0", name="ck_stock_doc_lines_cost"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("stock_docs.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"))
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[int | None] = mapped_column(BigInteger)
    serial: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(Text, default="")
    doc: Mapped[StockDoc] = relationship(back_populates="lines")


class StockBalance(Base):
    """Tồn hiện tại theo kho và mã hàng. Chỉ app/stock_posting.py ghi vào bảng này."""

    __tablename__ = "stock_balances"
    __table_args__ = (
        CheckConstraint("qty >= 0", name="ck_stock_balances_qty"),
        CheckConstraint("value >= 0", name="ck_stock_balances_value"),
        CheckConstraint("qty > 0 or value = 0", name="ck_stock_balances_empty"),
        Index("ix_stock_balances_updated_at", "updated_at"),
    )

    warehouse_code: Mapped[str] = mapped_column(ForeignKey("warehouses.code"), primary_key=True)
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"), primary_key=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal(0))
    value: Mapped[int] = mapped_column(BigInteger, default=0)
    # Giá vốn bình quân; khi tồn về 0 vẫn giữ giá lần cuối để kiểm kê tăng tồn có giá tham chiếu.
    avg_cost: Mapped[int] = mapped_column(BigInteger, default=0)
    # 0126: giờ tồn/giá vốn đổi lần cuối (trigger), cổng ONE đọc product-costs tăng dần.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class StockLedger(Base):
    """Sổ kho: mỗi dòng là một lần tồn thay đổi do phiếu. Chỉ thêm, database chặn sửa và xóa."""

    __tablename__ = "stock_ledger"
    __table_args__ = (
        CheckConstraint("qty_in >= 0 and qty_out >= 0 and (qty_in > 0) <> (qty_out > 0)", name="ck_stock_ledger_qty"),
        Index("ix_stock_ledger_card", "warehouse_code", "product_code", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    warehouse_code: Mapped[str] = mapped_column(ForeignKey("warehouses.code"))
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"))
    doc_id: Mapped[int] = mapped_column(ForeignKey("stock_docs.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    # True với các dòng đảo ngược khi hủy phiếu đã ghi sổ.
    is_reversal: Mapped[bool] = mapped_column(Boolean, default=False)
    qty_in: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal(0))
    qty_out: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal(0))
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    # Giá trị nhập (dương) hoặc xuất (âm), đơn vị đồng.
    amount: Mapped[int] = mapped_column(BigInteger)
    balance_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    balance_value: Mapped[int] = mapped_column(BigInteger)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StockMinLevel(Base):
    """Mức cảnh báo theo kho/mã hàng; min_qty=0 tắt cảnh báo, không xóa."""

    __tablename__ = "stock_min_levels"
    __table_args__ = (CheckConstraint("min_qty >= 0", name="ck_stock_min_levels_qty"),)

    warehouse_code: Mapped[str] = mapped_column(ForeignKey("warehouses.code"), primary_key=True)
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"), primary_key=True)
    min_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal(0))
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))

    __mapper_args__ = {"version_id_col": version}


SERVICE_KINDS = ("SUA_TAI_CHO", "MANG_VE", "BAO_HANH", "MUC_DINH_KY")
SERVICE_PRIORITIES = ("KHAN", "GAP", "THUONG")
SERVICE_STATUSES = ("MOI", "DA_GIAO", "DA_NHAN", "DA_HEN", "DANG_LAM", "CHO_LINH_KIEN", "TAM_DUNG", "HOAN_THANH", "DA_DONG", "KHONG_LAM_DUOC", "DA_HUY")
VAT_RATES = (0, 5, 8, 10)


def _in(column: str, values) -> str:
    return f"{column} in (" + ",".join(f"'{v}'" for v in values) + ")"


class ServiceTicket(Base):
    """Phiếu dịch vụ (D2): một việc sửa chữa, bảo hành hoặc giao mực, số DV-26-00001."""

    __tablename__ = "service_tickets"
    __table_args__ = (
        CheckConstraint('warranty_months is null or warranty_months in (0,1,2,3,6,12)', name='ck_service_tickets_warranty_months'),
        CheckConstraint("kind is null or " + _in("kind", SERVICE_KINDS), name="ck_service_tickets_kind"),
        CheckConstraint(_in("priority", SERVICE_PRIORITIES), name="ck_service_tickets_priority"),
        CheckConstraint(_in("status", SERVICE_STATUSES), name="ck_service_tickets_status"),
        CheckConstraint("status = 'MOI' or assignee_id is not null or status = 'DA_HUY' or counter_intake", name="ck_service_tickets_assignee"),
        CheckConstraint("(warranty_of_id is null and warranty_basis is null) or (kind is not null and kind = 'BAO_HANH' and warranty_basis in ('PHIEU_TRUOC','MAY_CON_HAN','HET_HAN'))", name='ck_service_tickets_warranty'),
        CheckConstraint("warranty_of_id is null or warranty_of_id <> id", name='ck_service_tickets_warranty_self'),
        CheckConstraint("appointment_slot in ('SANG','CHIEU','GIO') and appointment_at is not null or appointment_slot is null", name='ck_service_tickets_slot'),
        Index("ix_service_tickets_open", "status", "due_at"),
        CheckConstraint("hold_reason in ('','CHO_KHACH_DUYET','CHO_KY_THUAT_KHAC','CHO_DOI_TAC','HEN_NGAY_KHAC','KHAC','SUA_XONG_CHO_TRA','CHO_SUA_XUONG')", name="ck_service_tickets_hold_reason"),
        CheckConstraint("billing in ('THU_TIEN','MIEN_PHI')", name="ck_service_tickets_billing"),
        CheckConstraint("billing <> 'MIEN_PHI' or free_reason <> ''", name="ck_service_tickets_free_reason"),
        CheckConstraint("(priced_at is null) = (total is null)", name="ck_service_tickets_priced"),
        CheckConstraint("lead_source in ('','GOI_THO','TAI_CHO','GIOI_THIEU','CUA_HANG')", name="ck_service_tickets_lead_source"),
        CheckConstraint("(confirmed_at is null) = (confirmed_by is null)", name="ck_service_tickets_confirmed"),
        Index("ix_service_tickets_updated_at", "updated_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    split_from_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id',name='fk_service_tickets_split_from'),index=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey("customers.code"), index=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("customer_sites.id"))
    serial: Mapped[str | None] = mapped_column(ForeignKey("equipment.serial"), index=True)
    kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    priority: Mapped[str] = mapped_column(String(8), default="THUONG")
    symptom: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="MOI")
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    appointment_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    appointment_slot: Mapped[str | None] = mapped_column(String(5))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hold_reason: Mapped[str] = mapped_column(String(24), default="", server_default="")
    status_reason: Mapped[str] = mapped_column(Text, default="")
    # Thợ xin chuyển việc: lý do chờ điều phối duyệt (giao thợ khác) hoặc từ chối.
    transfer_request: Mapped[str] = mapped_column(Text, default="")
    warranty_of_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id', name='fk_service_tickets_warranty_of'), index=True)
    warranty_basis: Mapped[str | None] = mapped_column(String(16))
    # Tiền (D6): THU_TIEN hoặc MIEN_PHI kèm lý do. Tổng chỉ ghi khi hoàn thành (khóa giá), null là chưa khóa.
    billing: Mapped[str | None] = mapped_column(String(8))
    free_reason: Mapped[str] = mapped_column(Text, default="")
    # Thẻ B: thợ ghi lỗi thực tế gặp và cách đã xử lý khi hoàn thành.
    fault_found: Mapped[str] = mapped_column(Text, default="", server_default="")
    fix_done: Mapped[str] = mapped_column(Text, default="", server_default="")
    subtotal: Mapped[int | None] = mapped_column(BigInteger)
    vat_total: Mapped[int | None] = mapped_column(BigInteger)
    total: Mapped[int | None] = mapped_column(BigInteger)
    receivable: Mapped[int | None] = mapped_column(BigInteger)
    priced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # ngày hoàn thành GĐ sửa tay (0111)
    repaired_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_service_tickets_repaired_by'))
    quote_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quote_approved_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_service_tickets_quote_approved_by'))
    promised_return_on: Mapped[date | None] = mapped_column(Date)
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Khách mang máy tới quầy (TUẤN 26/10/2026): nhận và trả tại quầy, không bắt buộc thợ được giao.
    counter_intake: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    # Thợ tự nhận (TUẤN 04/11/2026): phiếu mới chưa giao hiện ở màn tất cả thợ tới giờ này; null là không mở.
    self_claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Thợ tự tạo phiếu phát sinh ngoài app (TUẤN duyệt 05/12/2026): làm ngay, điều phối xác nhận sau.
    # Chưa xác nhận thì chưa tính hoa hồng. lead_source: khách đến từ đâu (GOI_THO / TAI_CHO / GIOI_THIEU / CUA_HANG).
    tech_created: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    lead_source: Mapped[str] = mapped_column(String(16), default='', server_default='')
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_service_tickets_confirmed_by'))
    warranty_months: Mapped[int | None] = mapped_column(SmallInteger)
    warranty_scope: Mapped[str | None] = mapped_column(String(200), default='', server_default='')
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 0126: giờ sửa cuối (trigger, kể cả Báo thu của phiếu) cho cổng ONE.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)

    steps: Mapped[list["ServiceStep"]] = relationship(order_by="ServiceStep.id", viewonly=True)
    lines: Mapped[list["ServiceLine"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="ServiceLine.line_no"
    )

    __mapper_args__ = {"version_id_col": version}


class ServiceStep(Base):
    """Lịch sử phiếu dịch vụ: mỗi lần tạo, giao, chuyển trạng thái một dòng. Chỉ thêm."""

    __tablename__ = "service_steps"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("service_tickets.id"), index=True)
    action: Mapped[str] = mapped_column(String(32))
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


VISIT_OUTCOMES = ('XONG', 'HEN_LAI', 'KHONG_GAP_KHACH', 'CHO_LINH_KIEN', 'TAM_DUNG',
                  'KHONG_LAM_DUOC', 'CHUYEN_THO', 'HUY')


class ServiceVisit(Base):
    """Một lần đến khách; chỉ được chốt lượt mở một lần, không xóa."""
    __tablename__ = 'service_visits'
    __table_args__ = (
        CheckConstraint(_in('outcome', VISIT_OUTCOMES), name='ck_service_visits_outcome'),
        CheckConstraint('(ended_at is null) = (outcome is null)', name='ck_service_visits_closed'),
        CheckConstraint('ended_at is null or ended_at >= started_at', name='ck_service_visits_time'),
        CheckConstraint("(outcome <> 'KHONG_GAP_KHACH' or next_appointment_at is not null) and (outcome not in ('HEN_LAI','KHONG_GAP_KHACH') or btrim(note) <> '')", name='ck_service_visits_appointment'),
        Index('uq_service_visits_open_ticket', 'ticket_id', unique=True, postgresql_where=text('ended_at is null')),
        Index('ix_service_visits_technician_started', 'technician_id', 'started_at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey('service_tickets.id'), index=True)
    technician_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    next_appointment_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Thẻ B: vị trí lúc bấm Đã đến khách (trình duyệt cho phép thì có, không thì để trống).
    arrive_lat: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    arrive_lng: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    arrive_accuracy: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class ServiceDraft(Base):
    """Thẻ B: nháp báo cáo hoàn thành của thợ, lưu lên máy chủ để mất sóng/tắt máy không mất."""
    __tablename__ = 'service_drafts'
    ticket_id: Mapped[int] = mapped_column(ForeignKey('service_tickets.id'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ServiceRecoveredPart(Base):
    """Linh kiện hỏng của khách, tách khỏi hàng tốt; giữ nguyên người đang cầm khi giao lại phiếu."""
    __tablename__ = 'service_recovered_parts'
    __table_args__ = (
        CheckConstraint('qty > 0', name='ck_recovered_parts_qty'),
        CheckConstraint("status in ('CHO_NOP','DA_NHAN','DA_HUY')", name='ck_recovered_parts_status'),
        CheckConstraint("(status = 'DA_NHAN' and warehouse_code is not null and stock_doc_id is not null and received_by is not null and received_at is not null) or (status <> 'DA_NHAN' and warehouse_code is null and stock_doc_id is null and received_by is null and received_at is null)", name='ck_recovered_parts_receipt'),
        CheckConstraint("(status = 'DA_HUY') = (btrim(void_reason) <> '')", name='ck_recovered_parts_reason'),
        Index('ix_recovered_parts_holder_status', 'holder_id', 'status'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey('service_tickets.id'), index=True)
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text)
    holder_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    status: Mapped[str] = mapped_column(String(8), default='CHO_NOP')
    warehouse_code: Mapped[str | None] = mapped_column(ForeignKey('warehouses.code'))
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    received_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class Attachment(Base):
    """Tệp đính kèm (D4) gắn vào một chứng từ bất kỳ. File nằm trên máy chủ, bảng chỉ giữ đường dẫn. Không xóa, chỉ ẩn."""

    __tablename__ = "attachments"
    __table_args__ = (
        CheckConstraint("size > 0", name="ck_attachments_size"),
        CheckConstraint("hidden = (hidden_reason <> '')", name="ck_attachments_hidden"),
        Index("ix_attachments_entity", "entity", "entity_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    entity: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64))
    tag: Mapped[str] = mapped_column(String(16), default="KHAC")
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(String(255))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    hidden_reason: Mapped[str] = mapped_column(Text, default="")
    hidden_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {"version_id_col": version}


class CustomerSite(Base):
    __tablename__ = "customer_sites"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey("customers.code"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str] = mapped_column(Text, default="")
    contact_name: Mapped[str] = mapped_column(String(200), default="")
    contact_phone: Mapped[str] = mapped_column(String(32), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __mapper_args__ = {"version_id_col": version}


class Equipment(Base):
    __tablename__ = "equipment"
    __table_args__ = (
        CheckConstraint("condition in ('MOI','CU')", name="ck_equipment_condition"),
        CheckConstraint("custody_location in ('TAI_KHACH','THO_GIU','KHO_KY_THUAT','DOI_TAC')", name="ck_equipment_custody_location"),
        CheckConstraint("(custody_location = 'THO_GIU') = (custody_holder_id is not null)", name="ck_equipment_custody_holder"),
        CheckConstraint("product_code is not null or model_name <> ''", name="ck_equipment_model"),
        Index("ix_equipment_search", "search_text", postgresql_using="gin", postgresql_ops={"search_text": "gin_trgm_ops"}),
    )

    serial: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Máy không có trong Hàng hóa (loại công ty không bán): product_code trống, tên máy ghi ở model_name.
    product_code: Mapped[str | None] = mapped_column(ForeignKey("products.code"))
    model_name: Mapped[str] = mapped_column(String(160), default="", server_default="")
    customer_code: Mapped[str | None] = mapped_column(ForeignKey("customers.code"), index=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("customer_sites.id"))
    warranty_until: Mapped[date | None] = mapped_column(Date)
    support_until: Mapped[date | None] = mapped_column(Date)
    # Máy đã bị từ chối bảo hành (TUẤN 19/11/2026): lần sau không tự Miễn phí, màn nhận máy cảnh báo đỏ.
    warranty_void_on: Mapped[date | None] = mapped_column(Date)
    warranty_void_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    warranty_void_ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id', name='fk_equipment_warranty_void_ticket', use_alter=True))
    condition: Mapped[str] = mapped_column(String(3), default="MOI")
    note: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    search_text: Mapped[str] = mapped_column(Text, default="")
    custody_location: Mapped[str] = mapped_column(String(16), default='TAI_KHACH', server_default='TAI_KHACH')
    custody_holder_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    custody_ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id', name='fk_equipment_custody_ticket', use_alter=True), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __mapper_args__ = {"version_id_col": version}


class ServiceLine(Base):
    """Dòng tiền của phiếu dịch vụ (D6): phí công (PHI) hoặc vật tư theo mã TD (VAT_TU) xuất từ một kho."""

    __tablename__ = "service_lines"
    __table_args__ = (
        UniqueConstraint("ticket_id", "line_no", name="uq_service_lines_no"),
        CheckConstraint("kind in ('PHI','VAT_TU')", name="ck_service_lines_kind"),
        CheckConstraint("(kind = 'VAT_TU') = (product_code is not null and warehouse_code is not null)", name="ck_service_lines_part"),
        CheckConstraint("qty > 0", name="ck_service_lines_qty"),
        CheckConstraint("unit_price >= 0 and amount >= 0 and vat_amount >= 0", name="ck_service_lines_money"),
        CheckConstraint(_in("vat_rate", VAT_RATES).replace("'", ""), name="ck_service_lines_vat"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("service_tickets.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8))
    product_code: Mapped[str | None] = mapped_column(ForeignKey("products.code"))
    warehouse_code: Mapped[str | None] = mapped_column(ForeignKey("warehouses.code"))
    description: Mapped[str] = mapped_column(Text, default="")
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[int] = mapped_column(BigInteger)
    vat_rate: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    # Phiếu xuất kho đã ghi sổ cho dòng vật tư; null khi chưa hoàn thành hoặc đã mở lại.
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey("stock_docs.id"))

    ticket: Mapped["ServiceTicket"] = relationship(back_populates="lines")


SERVICE_EXPENSE_KINDS = ('LINH_KIEN', 'DOI_TAC', 'GUI_HANG', 'GUI_XE', 'CHO_MAY', 'KHAC')
SERVICE_EXPENSE_STATUSES = ('CHO_DUYET', 'DA_DUYET', 'TU_CHOI', 'DA_HUY', 'DA_HOAN')


class ServiceExpense(Base):
    """Chi phí phát sinh nội bộ theo phiếu dịch vụ hoặc đơn bán (TUẤN 30/10 + 16/11/2026): không qua kho, không đổi giá báo
    khách. Duyệt rồi tính vào giá vốn đơn (cost = chưa VAT); kế toán chi bằng phiếu chi cho người ứng hoặc đối tác."""
    __tablename__ = 'service_expenses'
    __table_args__ = (
        CheckConstraint('(ticket_id is null) <> (order_id is null) and (delivery_id is null or order_id is not null)', name='ck_service_expenses_target'),
        CheckConstraint("payer in ('NV_UNG','DOI_TAC')", name='ck_service_expenses_payer'),
        CheckConstraint("payer <> 'DOI_TAC' or btrim(place) <> ''", name='ck_service_expenses_partner'),
        CheckConstraint('vat_rate in (0,8,10)', name='ck_service_expenses_vat'),
        CheckConstraint('cost > 0 and cost <= amount', name='ck_service_expenses_cost'),
        CheckConstraint(_in('kind', SERVICE_EXPENSE_KINDS), name='ck_service_expenses_kind'),
        CheckConstraint(_in('status', SERVICE_EXPENSE_STATUSES), name='ck_service_expenses_status'),
        CheckConstraint('amount > 0', name='ck_service_expenses_amount'),
        CheckConstraint("btrim(description) <> ''", name='ck_service_expenses_description'),
        CheckConstraint("(status = 'DA_HOAN') = (cash_doc_id is not null and paid_at is not null and paid_by is not null)", name='ck_service_expenses_paid'),
        CheckConstraint("status <> 'TU_CHOI' or btrim(decision_note) <> ''", name='ck_service_expenses_reject_note'),
        Index('ix_service_expenses_status_tech', 'status', 'technician_id'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'), index=True)
    delivery_id: Mapped[int | None] = mapped_column(ForeignKey('sales_deliveries.id'))
    technician_id: Mapped[int] = mapped_column(ForeignKey('users.id'))  # người ghi (người ứng khi payer=NV_UNG)
    payer: Mapped[str] = mapped_column(String(8), default='NV_UNG', server_default='NV_UNG')
    vat_rate: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    cost: Mapped[int] = mapped_column(BigInteger)  # giá vốn tính vào đơn, chưa VAT
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    kind: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(Text)
    place: Mapped[str] = mapped_column(Text, default='', server_default='')
    amount: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default='CHO_DUYET', server_default='CHO_DUYET')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    cash_doc_id: Mapped[int | None] = mapped_column(ForeignKey('cash_docs.id'))
    paid_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


QUOTE_STATUSES = ('NHAP', 'DA_GUI', 'CHAP_NHAN', 'TU_CHOI', 'DA_HUY')


class Quote(Base):
    __tablename__ = 'quotes'
    __table_args__ = (
        CheckConstraint(_in('status', QUOTE_STATUSES), name='ck_quotes_status'),
        CheckConstraint('subtotal >= 0 and vat_total >= 0 and total = subtotal + vat_total', name='ck_quotes_money'),
        CheckConstraint('discount_amount >= 0', name='ck_quotes_discount'),
        Index('ix_quotes_status_valid', 'status', 'valid_until'),
        CheckConstraint("lead_source is null or lead_source in ('WEB','GOOGLE_MAPS','FACEBOOK','ZALO','SHOPEE','TIKTOK_SHOP','KHACH_CU','GIOI_THIEU','CUA_HANG','KHAC')", name='ck_quotes_lead_source'),
        Index('ix_quotes_campaign_code', 'campaign_code', postgresql_where=text('campaign_code is not null')),
        Index('ix_quotes_updated_at', 'updated_at', 'id'),
        Index('ix_quotes_lead_ref', 'lead_ref', postgresql_where=text('lead_ref is not null')),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'), index=True)
    contact_name: Mapped[str] = mapped_column(String(200), default='')
    valid_until: Mapped[date] = mapped_column(Date, server_default=func.timezone('Asia/Ho_Chi_Minh', func.now()).cast(Date) + 7)
    status: Mapped[str] = mapped_column(String(16), default='NHAP')
    note: Mapped[str] = mapped_column(Text, default='')
    cancel_reason: Mapped[str] = mapped_column(Text, default='')
    replaced_by_id: Mapped[int | None] = mapped_column(ForeignKey('quotes.id'))
    price_includes_vat: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    discount_amount: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text('0'))
    subtotal: Mapped[int] = mapped_column(BigInteger, default=0)
    vat_total: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger, default=0)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 0106 Nguồn khách cho Growth OS (không bắt buộc) + giờ sửa cuối để Growth OS đọc lại.
    lead_source: Mapped[str | None] = mapped_column(String(16))
    campaign_code: Mapped[str | None] = mapped_column(String(40))
    lead_ref: Mapped[str | None] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)

    lines: Mapped[list['QuoteLine']] = relationship(back_populates='quote', cascade='all, delete-orphan', order_by='QuoteLine.line_no')
    __mapper_args__ = {'version_id_col': version}


class QuoteLine(Base):
    __tablename__ = 'quote_lines'
    __table_args__ = (
        CheckConstraint('qty > 0', name='ck_quote_lines_qty'),
        CheckConstraint('unit_price >= 0 and amount >= 0 and vat_amount >= 0', name='ck_quote_lines_money'),
        CheckConstraint(_in('vat_rate', VAT_RATES).replace("'", ''), name='ck_quote_lines_vat'),
    )

    quote_id: Mapped[int] = mapped_column(ForeignKey('quotes.id'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_code: Mapped[str | None] = mapped_column(ForeignKey('products.code'))
    description: Mapped[str] = mapped_column(Text)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit: Mapped[str] = mapped_column(String(32))
    unit_price: Mapped[int] = mapped_column(BigInteger)
    vat_rate: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)

    quote: Mapped['Quote'] = relationship(back_populates='lines')


FULFILLMENTS = ('TAI_QUAY','KHACH_LAY_SAU','THO_GIAO','VAN_CHUYEN')
PAYMENT_TERMS = ('TRA_NGAY','DAT_COC','CONG_NO')


SALES_ORDER_STATUSES = ('NHAP', 'DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO', 'DA_HUY')


class SalesOrder(Base):
    __tablename__ = 'sales_orders'
    __table_args__ = (
        CheckConstraint(_in('status', SALES_ORDER_STATUSES), name='ck_sales_orders_status'),
        CheckConstraint('subtotal >= 0 and vat_total >= 0 and total = subtotal + vat_total', name='ck_sales_orders_money'),
        CheckConstraint('discount_amount >= 0', name='ck_sales_orders_discount'),
        CheckConstraint('receivable is null or receivable >= 0', name='ck_sales_orders_receivable'),
        CheckConstraint(_in('fulfillment', FULFILLMENTS), name='ck_sales_orders_fulfillment'),
        CheckConstraint(_in('payment_term', PAYMENT_TERMS), name='ck_sales_orders_payment_term'),
        CheckConstraint('due_days between 0 and 180', name='ck_sales_orders_due_days'),
        CheckConstraint("payment_term <> 'DAT_COC' or (deposit_amount is not null and deposit_amount > 0 and deposit_amount <= total)", name='ck_sales_orders_deposit'),
        Index('uq_sales_orders_active_quote', 'quote_id', unique=True,
              postgresql_where=text("quote_id is not null and status <> 'DA_HUY'")),
        Index('ix_sales_orders_status_created', 'status', 'created_at'),
        CheckConstraint("lead_source is null or lead_source in ('WEB','GOOGLE_MAPS','FACEBOOK','ZALO','SHOPEE','TIKTOK_SHOP','KHACH_CU','GIOI_THIEU','CUA_HANG','KHAC')", name='ck_sales_orders_lead_source'),
        Index('ix_sales_orders_campaign_code', 'campaign_code', postgresql_where=text('campaign_code is not null')),
        Index('ix_sales_orders_updated_at', 'updated_at', 'id'),
        Index('ix_sales_orders_web_order_ref', 'web_order_ref', postgresql_where=text('web_order_ref is not null')),
        Index('ix_sales_orders_lead_ref', 'lead_ref', postgresql_where=text('lead_ref is not null')),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'), index=True)
    quote_id: Mapped[int | None] = mapped_column(ForeignKey('quotes.id'))
    contact_name: Mapped[str] = mapped_column(String(200), default='')
    delivery_address: Mapped[str] = mapped_column(Text, default='')
    # Giao tới địa điểm đã lưu của khách + SĐT người nhận (TUẤN duyệt 23/12/2026, migration 0136).
    delivery_site_id: Mapped[int | None] = mapped_column(ForeignKey('customer_sites.id'))
    recipient_phone: Mapped[str] = mapped_column(String(32), default='', server_default='')
    promised_date: Mapped[date | None] = mapped_column(Date)
    delivery_assignee_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    delivery_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    service_ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    fulfillment: Mapped[str] = mapped_column(String(16), default='TAI_QUAY', server_default='TAI_QUAY')
    payment_term: Mapped[str] = mapped_column(String(16), default='TRA_NGAY', server_default='TRA_NGAY')
    due_days: Mapped[int] = mapped_column(Integer, default=30, server_default=text('30'))
    deposit_amount: Mapped[int | None] = mapped_column(BigInteger)
    credit_override_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    credit_override_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(16), default='NHAP')
    cancel_reason: Mapped[str] = mapped_column(Text, default='')
    price_includes_vat: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    discount_amount: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text('0'))
    subtotal: Mapped[int] = mapped_column(BigInteger, default=0)
    vat_total: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger, default=0)
    receivable: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    # Người bán (TUẤN duyệt 29/12/2026, migration 0148): lập hộ thì khác người lập; trống = người lập. Hoa hồng, báo cáo tính theo người này.
    seller_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_sales_orders_seller_id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 0106 Nguồn khách cho Growth OS (không bắt buộc) + giờ sửa cuối để Growth OS đọc lại.
    lead_source: Mapped[str | None] = mapped_column(String(16))
    campaign_code: Mapped[str | None] = mapped_column(String(40))
    lead_ref: Mapped[str | None] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    web_order_ref: Mapped[str | None] = mapped_column(String(60))
    version: Mapped[int] = mapped_column(Integer, default=1)

    delivery_site: Mapped['CustomerSite | None'] = relationship(lazy='select')
    lines: Mapped[list['SalesOrderLine']] = relationship(back_populates='order', cascade='all, delete-orphan',
                                                        order_by='SalesOrderLine.line_no')
    __mapper_args__ = {'version_id_col': version}


class SalesOrderLine(Base):
    __tablename__ = 'sales_order_lines'
    __table_args__ = (
        CheckConstraint("kind in ('HANG','KHAC')", name='ck_sales_order_lines_kind'),
        CheckConstraint("(kind = 'HANG' and product_code is not null) or "
                        "(kind = 'KHAC' and product_code is null and warehouse_code is null)",
                        name='ck_sales_order_lines_product_warehouse'),
        CheckConstraint('qty > 0', name='ck_sales_order_lines_qty'),
        CheckConstraint('closed_qty >= 0 and closed_qty <= qty', name='ck_sales_order_lines_closed_qty'),
        CheckConstraint('unit_price >= 0 and amount >= 0 and vat_amount >= 0', name='ck_sales_order_lines_money'),
        CheckConstraint(_in('vat_rate', VAT_RATES).replace("'", ''), name='ck_sales_order_lines_vat'),
        CheckConstraint("kind = 'HANG' or stock_doc_id is null", name='ck_sales_order_lines_stock_doc'),
    )

    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    product_code: Mapped[str | None] = mapped_column(ForeignKey('products.code'))
    warehouse_code: Mapped[str | None] = mapped_column(ForeignKey('warehouses.code'))
    description: Mapped[str] = mapped_column(Text)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    closed_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0, server_default=text('0'))
    unit: Mapped[str] = mapped_column(String(32))
    unit_price: Mapped[int] = mapped_column(BigInteger)
    vat_rate: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    # Dòng tặng kèm / gắn kèm (TUẤN duyệt 29/12/2026): giá 0, vẫn xuất kho, không hỏi lý do dưới giá vốn.
    is_gift: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'))
    # Serial máy ghi sẵn trên đơn (lúc lập đơn hoặc kho bàn giao cho thợ); lúc giao app tự điền, chỉ hỏi máy còn thiếu (TUẤN 17/12/2026).
    serials: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list, server_default='{}')

    order: Mapped['SalesOrder'] = relationship(back_populates='lines')


SALES_RECEIPT_STATUSES = ('CHO_XAC_NHAN', 'DA_XAC_NHAN', 'TU_CHOI', 'DA_HUY')
SALES_RECEIPT_METHODS = ('TIEN_MAT', 'CHUYEN_KHOAN')


class CustomerOpeningDebt(Base):
    """Nợ cũ của khách trước khi dùng app (gồm VAT). Một khách một dòng; Báo thu trừ dần như đơn bán."""
    __tablename__ = 'customer_opening_debts'
    __table_args__ = (CheckConstraint('amount > 0', name='ck_customer_opening_debts_amount'),
                      Index('ix_customer_opening_debts_updated_at', 'updated_at', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'), unique=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    as_of: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {'version_id_col': version}

    @property
    def receivable(self) -> int:
        return self.amount


class SalesReceipt(Base):
    __tablename__ = 'sales_receipts'
    __table_args__ = (
        CheckConstraint(_in('method', SALES_RECEIPT_METHODS), name='ck_sales_receipts_method'),
        CheckConstraint(_in('status', SALES_RECEIPT_STATUSES), name='ck_sales_receipts_status'),
        CheckConstraint('amount > 0', name='ck_sales_receipts_amount'),
        CheckConstraint('(order_id is not null)::int + (ticket_id is not null)::int + (opening_id is not null)::int = 1', name='ck_sales_receipts_source'),
        Index('ix_sales_receipts_order_status', 'order_id', 'status'),
        Index('ix_sales_receipts_opening_status', 'opening_id', 'status'),
        Index('ix_sales_receipts_ticket_status', 'ticket_id', 'status'),
        Index('ix_sales_receipts_status_reported', 'status', 'reported_at'),
        Index('ix_sales_receipts_replaced_by', 'replaced_by_id', unique=True, postgresql_where='replaced_by_id is not null'),
        Index('ix_sales_receipts_updated_at', 'updated_at', 'id'),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    opening_id: Mapped[int | None] = mapped_column(ForeignKey('customer_opening_debts.id'))
    cash_doc_id: Mapped[int | None] = mapped_column(ForeignKey('cash_docs.id'))
    method: Mapped[str] = mapped_column(String(16))
    amount: Mapped[int] = mapped_column(BigInteger)
    received_at: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(16), default='CHO_XAC_NHAN')
    # Đổi hình thức (0087): BT cũ trỏ sang BT thay thế; BT mới tìm BT cũ qua cột này.
    replaced_by_id: Mapped[int | None] = mapped_column(ForeignKey('sales_receipts.id'))
    reason: Mapped[str] = mapped_column(Text, default='')
    reported_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0126: giờ sửa cuối (trigger) cho cổng ONE.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {'version_id_col': version}


class Fund(Base):
    __tablename__ = 'funds'
    __table_args__ = (
        CheckConstraint("kind in ('TIEN_MAT','NGAN_HANG')", name='ck_funds_kind'),
        CheckConstraint("kind <> 'NGAN_HANG' or length(trim(account_no)) > 0", name='ck_funds_account'),
        CheckConstraint("bank_bin = '' or bank_bin ~ '^[0-9]{6}$'", name='ck_funds_bank_bin'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(16))
    bank_name: Mapped[str] = mapped_column(String(300), default='')
    account_no: Mapped[str] = mapped_column(String(100), default='')
    # 0088 VietQR: mã BIN NAPAS 6 số và tên chủ tài khoản (không dấu) để in QR chuyển khoản.
    bank_bin: Mapped[str] = mapped_column(String(8), default='', server_default='')
    account_name: Mapped[str] = mapped_column(String(100), default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='')
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    search_text: Mapped[str] = mapped_column(Text, default='')
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {'version_id_col': version}


class CashCategory(Base):
    __tablename__ = 'cash_categories'
    __table_args__ = (CheckConstraint("direction in ('THU','CHI')", name='ck_cash_categories_direction'),
                      CheckConstraint("pl_kind in ('CHI_PHI','KHONG_TINH','CHU_SO_HUU')", name='ck_cash_categories_pl_kind'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    direction: Mapped[str] = mapped_column(String(3))
    note: Mapped[str] = mapped_column(Text, default='')
    # 0089 Lãi ròng tháng: phiếu chi của danh mục CHI_PHI tính vào chi phí hoạt động; KHONG_TINH đã nằm ở giá vốn/lương/doanh thu;
    # CHU_SO_HUU là tiền giám đốc rút, hiện riêng. pl_group gom nhóm trên báo cáo (Mặt bằng, Vận chuyển…).
    pl_kind: Mapped[str] = mapped_column(String(16), default='CHI_PHI', server_default='CHI_PHI')
    pl_group: Mapped[str] = mapped_column(String(100), default='', server_default='')
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    search_text: Mapped[str] = mapped_column(Text, default='')
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {'version_id_col': version}


class PlAdjustment(Base):
    """Chi phí ngoài sổ theo tháng (0089): khoản không có phiếu chi trong tháng nhưng là chi phí thật (mặt bằng trả trước, khấu hao, thuế ước)."""
    __tablename__ = 'pl_adjustments'
    __table_args__ = (CheckConstraint('extract(day from month)=1', name='ck_pl_adjustments_month'),
                      CheckConstraint('amount > 0', name='ck_pl_adjustments_amount'),
                      CheckConstraint("btrim(name) <> ''", name='ck_pl_adjustments_name'),
                      Index('ix_pl_adjustments_month', 'month'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    month: Mapped[date] = mapped_column(Date)
    name: Mapped[str] = mapped_column(String(200))
    pl_group: Mapped[str] = mapped_column(String(100), default='', server_default='')
    amount: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class PlSetting(Base):
    """Tham số báo cáo lãi ròng (0089): LUONG_GIAM_DOC = lương giám đốc mục tiêu mỗi tháng, chỉ để tính dòng Còn lại."""
    __tablename__ = 'pl_settings'
    __table_args__ = (CheckConstraint('amount >= 0', name='ck_pl_settings_amount'),)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class QuoteTerm(Base):
    """0110: điều kiện bảo hành in trên báo giá sửa gửi khách (key DIEU_KIEN_BH, mỗi dòng một điều kiện)."""
    __tablename__ = 'quote_terms'
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class FinanceMapping(Base):
    __tablename__ = 'finance_mappings'
    __table_args__ = (
        CheckConstraint("key in ('THU_TIEN_MAT','THU_CHUYEN_KHOAN','DANH_MUC_BAN_HANG','DANH_MUC_DICH_VU','DANH_MUC_MUA_HANG','DANH_MUC_HOAN_TIEN_BAN','DANH_MUC_LUONG','DANH_MUC_CHI_PHI_THO')", name='ck_finance_mappings_key'),
        CheckConstraint("(key in ('THU_TIEN_MAT','THU_CHUYEN_KHOAN') and category_code is null) or "
                        "(key in ('DANH_MUC_BAN_HANG','DANH_MUC_DICH_VU','DANH_MUC_MUA_HANG','DANH_MUC_HOAN_TIEN_BAN','DANH_MUC_LUONG','DANH_MUC_CHI_PHI_THO') and fund_code is null)", name='ck_finance_mappings_target'),
    )
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    fund_code: Mapped[str | None] = mapped_column(ForeignKey('funds.code'))
    category_code: Mapped[str | None] = mapped_column(ForeignKey('cash_categories.code'))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {'version_id_col': version}


class CashDoc(Base):
    __tablename__ = 'cash_docs'
    __table_args__ = (
        CheckConstraint("kind in ('PT','PC','CQ')", name='ck_cash_docs_kind'),
        CheckConstraint("status in ('NHAP','DA_GHI','DA_HUY')", name='ck_cash_docs_status'),
        CheckConstraint('amount > 0', name='ck_cash_docs_amount'),
        CheckConstraint("(kind='CQ' and to_fund_code is not null and to_fund_code <> fund_code) or (kind<>'CQ' and to_fund_code is null)", name='ck_cash_docs_transfer'),
        CheckConstraint("((kind='CQ' or is_opening) and category_code is null) or (kind in ('PT','PC') and not is_opening and category_code is not null)", name='ck_cash_docs_category'),
        CheckConstraint("not is_opening or kind <> 'CQ'", name='ck_cash_docs_opening'),
        CheckConstraint('customer_code is null or supplier_code is null', name='ck_cash_docs_partner'),
        CheckConstraint("(source_type is null and source_id is null) or (source_type is not null and source_id is not null and length(trim(source_type))>0 and length(trim(source_id))>0)", name='ck_cash_docs_source'),
        Index('uq_cash_docs_active_source','source_type','source_id',unique=True,
              postgresql_where=text("source_type is not null and source_id is not null and status <> 'DA_HUY'")),
        Index('ix_cash_docs_date','doc_date','id'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(2))
    doc_date: Mapped[date] = mapped_column(Date)
    fund_code: Mapped[str] = mapped_column(ForeignKey('funds.code'))
    to_fund_code: Mapped[str | None] = mapped_column(ForeignKey('funds.code'))
    category_code: Mapped[str | None] = mapped_column(ForeignKey('cash_categories.code'))
    amount: Mapped[int] = mapped_column(BigInteger)
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))
    supplier_code: Mapped[str | None] = mapped_column(ForeignKey('suppliers.code'))
    partner_name: Mapped[str] = mapped_column(String(300), default='')
    description: Mapped[str] = mapped_column(Text, default='')
    is_opening: Mapped[bool] = mapped_column(Boolean, default=False)
    source_type: Mapped[str | None] = mapped_column(String(64))
    source_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(8), default='NHAP')
    void_reason: Mapped[str] = mapped_column(Text, default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    posted_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {'version_id_col': version}


class FundBalance(Base):
    __tablename__ = 'fund_balances'
    __table_args__ = (CheckConstraint('balance >= 0',name='ck_fund_balances_nonnegative'),)
    fund_code: Mapped[str] = mapped_column(ForeignKey('funds.code'), primary_key=True)
    balance: Mapped[int] = mapped_column(BigInteger, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {'version_id_col': version}


class FundLedger(Base):
    __tablename__ = 'fund_ledger'
    __table_args__ = (
        CheckConstraint('amount <> 0',name='ck_fund_ledger_amount'),
        CheckConstraint('balance_after >= 0',name='ck_fund_ledger_balance'),
        UniqueConstraint('doc_id','fund_code','is_reversal',name='uq_fund_ledger_move'),
        Index('ix_fund_ledger_statement','fund_code','entry_date','id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fund_code: Mapped[str] = mapped_column(ForeignKey('funds.code'))
    entry_date: Mapped[date] = mapped_column(Date)
    doc_id: Mapped[int] = mapped_column(ForeignKey('cash_docs.id'))
    amount: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    is_reversal: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DayClosing(Base):
    __tablename__ = 'day_closings'
    __table_args__ = (CheckConstraint("status in ('DA_CHOT','DA_MO')",name='ck_day_closings_status'),)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    day: Mapped[date] = mapped_column(Date,primary_key=True)
    status: Mapped[str] = mapped_column(String(8))
    closed_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    unlocked_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unlock_reason: Mapped[str] = mapped_column(Text,default='')
    version: Mapped[int] = mapped_column(Integer,default=1,nullable=False)
    __mapper_args__ = {'version_id_col': version}


class CashCorrection(Base):
    __tablename__ = 'cash_corrections'
    __table_args__ = (
        CheckConstraint("status in ('CHO_DUYET','DA_DUYET','TU_CHOI')",name='ck_cash_corrections_status'),
        CheckConstraint('new_amount > 0',name='ck_cash_corrections_amount'),
        Index('uq_cash_corrections_pending','doc_id',unique=True,postgresql_where=text("status='CHO_DUYET'")),
    )
    id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey('cash_docs.id'))
    reason: Mapped[str] = mapped_column(Text)
    new_amount: Mapped[int] = mapped_column(BigInteger)
    new_fund_code: Mapped[str] = mapped_column(ForeignKey('funds.code'))
    new_category_code: Mapped[str] = mapped_column(ForeignKey('cash_categories.code'))
    new_description: Mapped[str] = mapped_column(Text,default='')
    status: Mapped[str] = mapped_column(String(12),default='CHO_DUYET')
    requested_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decide_reason: Mapped[str] = mapped_column(Text,default='')
    new_doc_id: Mapped[int | None] = mapped_column(ForeignKey('cash_docs.id'))
    version: Mapped[int] = mapped_column(Integer,default=1,nullable=False)
    __mapper_args__ = {'version_id_col': version}


class FundCount(Base):
    """Kiểm quỹ (TUẤN duyệt mẫu 02/12/2026): số thực tế so với sổ; lệch thì lập PT/PC chênh lệch, giám đốc ghi sổ."""
    __tablename__ = 'fund_counts'
    __table_args__ = (
        CheckConstraint("status in ('KHOP','CHO_DUYET','DA_GHI','TU_CHOI')", name='ck_fund_counts_status'),
        CheckConstraint('real_amount >= 0', name='ck_fund_counts_real'),
        CheckConstraint("(diff = 0) = (status = 'KHOP')", name='ck_fund_counts_match'),
        CheckConstraint("diff = 0 or length(trim(note)) > 0", name='ck_fund_counts_note'),
        CheckConstraint("(status = 'DA_GHI') = (doc_id is not null)", name='ck_fund_counts_doc'),
        Index('uq_fund_counts_pending', 'fund_code', unique=True, postgresql_where=text("status='CHO_DUYET'")),
        Index('ix_fund_counts_fund', 'fund_code', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fund_code: Mapped[str] = mapped_column(ForeignKey('funds.code'))
    count_date: Mapped[date] = mapped_column(Date)
    book_amount: Mapped[int] = mapped_column(BigInteger)
    real_amount: Mapped[int] = mapped_column(BigInteger)
    diff: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(12))
    counted_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    counted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decide_reason: Mapped[str] = mapped_column(Text, default='')
    doc_id: Mapped[int | None] = mapped_column(ForeignKey('cash_docs.id'))
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {'version_id_col': version}


PURCHASE_ORDER_STATUSES = ('NHAP', 'DA_DAT', 'NHAN_MOT_PHAN', 'DA_NHAN', 'DA_HUY')


class PurchaseOrder(Base):
    __tablename__ = 'purchase_orders'
    __table_args__ = (
        CheckConstraint(_in('status', PURCHASE_ORDER_STATUSES), name='ck_purchase_orders_status'),
        CheckConstraint('subtotal >= 0 and vat_total >= 0 and total >= 0', name='ck_purchase_orders_money'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    supplier_code: Mapped[str] = mapped_column(ForeignKey('suppliers.code'))
    order_date: Mapped[date] = mapped_column(Date)
    expected_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default='NHAP')
    note: Mapped[str] = mapped_column(Text, default='')
    price_includes_vat: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    subtotal: Mapped[int] = mapped_column(BigInteger, default=0)
    vat_total: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger, default=0)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ordered_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str] = mapped_column(Text, default='')
    close_reason: Mapped[str] = mapped_column(Text, default='', server_default=text("''"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list['PurchaseOrderLine']] = relationship(back_populates='order', cascade='all, delete-orphan', order_by='PurchaseOrderLine.line_no')
    __mapper_args__ = {'version_id_col': version}


class PurchaseOrderLine(Base):
    __tablename__ = 'purchase_order_lines'
    __table_args__ = (
        UniqueConstraint('order_id', 'line_no', name='uq_purchase_order_lines_number'),
        CheckConstraint('qty > 0', name='ck_purchase_order_lines_qty'),
        CheckConstraint('unit_cost >= 0 and amount >= 0 and vat_amount >= 0', name='ck_purchase_order_lines_money'),
        CheckConstraint(_in('vat_rate', VAT_RATES).replace("'", ''), name='ck_purchase_order_lines_vat'),
        CheckConstraint('received_qty >= 0 and received_qty <= qty', name='ck_purchase_order_lines_received'),
        CheckConstraint('entered_price is null or entered_price >= 0', name='ck_purchase_order_lines_entered'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('purchase_orders.id'), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    # Đơn giá đã gồm VAT người dùng nhập (chỉ khi đơn price_includes_vat); unit_cost luôn là giá chưa VAT.
    entered_price: Mapped[int | None] = mapped_column(BigInteger)
    vat_rate: Mapped[int] = mapped_column(Integer)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    received_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0, server_default=text('0'))
    order: Mapped['PurchaseOrder'] = relationship(back_populates='lines')


class PurchaseReceipt(Base):
    __tablename__ = 'purchase_receipts'
    __table_args__ = (
        CheckConstraint("status in ('DA_GHI','DA_HUY')", name='ck_purchase_receipts_status'),
        CheckConstraint('amount >= 0 and vat_amount >= 0 and total >= 0', name='ck_purchase_receipts_money'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('purchase_orders.id'), index=True)
    stock_doc_id: Mapped[int] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    receipt_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    total: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(8), default='DA_GHI')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    void_reason: Mapped[str] = mapped_column(Text, default='')
    voided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list['PurchaseReceiptLine']] = relationship(back_populates='receipt', cascade='all, delete-orphan', order_by='PurchaseReceiptLine.id')
    __mapper_args__ = {'version_id_col': version}


class PurchaseReceiptLine(Base):
    __tablename__ = 'purchase_receipt_lines'
    __table_args__ = (
        CheckConstraint('qty > 0', name='ck_purchase_receipt_lines_qty'),
        CheckConstraint('unit_cost >= 0 and amount >= 0 and vat_amount >= 0', name='ck_purchase_receipt_lines_money'),
        CheckConstraint(_in('vat_rate', VAT_RATES).replace("'", ''), name='ck_purchase_receipt_lines_vat'),
        UniqueConstraint('receipt_id', 'order_line_id', name='uq_purchase_receipt_lines_order_line'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey('purchase_receipts.id'), index=True)
    order_line_id: Mapped[int] = mapped_column(ForeignKey('purchase_order_lines.id'), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    vat_rate: Mapped[int] = mapped_column(Integer)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    receipt: Mapped['PurchaseReceipt'] = relationship(back_populates='lines')


class SupplierPayment(Base):
    __tablename__ = 'supplier_payments'
    __table_args__ = (
        CheckConstraint("status in ('DA_GHI','DA_HUY')", name='ck_supplier_payments_status'),
        CheckConstraint('amount > 0', name='ck_supplier_payments_amount'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    supplier_code: Mapped[str] = mapped_column(ForeignKey('suppliers.code'), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey('purchase_orders.id'), index=True)
    fund_code: Mapped[str] = mapped_column(ForeignKey('funds.code'))
    amount: Mapped[int] = mapped_column(BigInteger)
    paid_at: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(8), default='DA_GHI')
    cash_doc_id: Mapped[int] = mapped_column(ForeignKey('cash_docs.id'), unique=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    void_reason: Mapped[str] = mapped_column(Text, default='')
    voided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {'version_id_col': version}


class SupplierOpeningDebt(Base):
    __tablename__ = 'supplier_opening_debts'
    __table_args__ = (CheckConstraint('amount >= 0', name='ck_supplier_opening_debts_amount'),)
    supplier_code: Mapped[str] = mapped_column(ForeignKey('suppliers.code'), primary_key=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    as_of: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    version: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {'version_id_col': version}


class PurchaseReturn(Base):
    __tablename__ = 'purchase_returns'
    __table_args__ = (
        CheckConstraint("status in ('DA_GHI','DA_HUY')", name='ck_purchase_returns_status'),
        CheckConstraint('amount >= 0 and vat_amount >= 0 and total >= 0', name='ck_purchase_returns_money'),
        CheckConstraint("length(trim(reason)) > 0", name='ck_purchase_returns_reason'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey('purchase_receipts.id'), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('purchase_orders.id'), index=True)
    supplier_code: Mapped[str] = mapped_column(ForeignKey('suppliers.code'), index=True)
    warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    stock_doc_id: Mapped[int] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    return_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    total: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(8), default='DA_GHI')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    void_reason: Mapped[str] = mapped_column(Text, default='')
    voided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list['PurchaseReturnLine']] = relationship(back_populates='return_doc', cascade='all, delete-orphan', order_by='PurchaseReturnLine.id')
    __mapper_args__ = {'version_id_col': version}


class PurchaseReturnLine(Base):
    __tablename__ = 'purchase_return_lines'
    __table_args__ = (
        CheckConstraint('qty > 0', name='ck_purchase_return_lines_qty'),
        CheckConstraint('unit_cost >= 0 and amount >= 0 and vat_amount >= 0', name='ck_purchase_return_lines_money'),
        CheckConstraint(_in('vat_rate', VAT_RATES).replace("'", ''), name='ck_purchase_return_lines_vat'),
        UniqueConstraint('return_id', 'receipt_line_id', name='uq_purchase_return_lines_receipt_line'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    return_id: Mapped[int] = mapped_column(ForeignKey('purchase_returns.id'), index=True)
    receipt_line_id: Mapped[int] = mapped_column(ForeignKey('purchase_receipt_lines.id'), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    vat_rate: Mapped[int] = mapped_column(Integer)
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    return_doc: Mapped['PurchaseReturn'] = relationship(back_populates='lines')


class DailyDigest(Base):
    """Ảnh chụp Tổng quan đã lưu; mỗi ngày giữ bản mới nhất."""

    __tablename__ = 'daily_digests'

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {'version_id_col': version}


class PartRequest(Base):
    """KT3: yêu cầu cấp linh kiện, không xóa."""
    __tablename__ = "part_requests"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_part_requests_qty"),
        CheckConstraint("btrim(reason) <> ''", name="ck_part_requests_reason"),
        CheckConstraint("status in ('CHO_CAP','DA_CAP','HET_HANG','DA_HUY')", name="ck_part_requests_status"),
        Index("ix_part_requests_ticket_id", "ticket_id"),
        Index("ix_part_requests_queue", "status", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    # Không gắn phiếu = thợ xin hàng mang theo, cấp vào kho riêng của người yêu cầu.
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("service_tickets.id"))
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"))
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), default="CHO_CAP")
    from_warehouse_code: Mapped[str | None] = mapped_column(ForeignKey("warehouses.code"))
    to_warehouse_code: Mapped[str | None] = mapped_column(ForeignKey("warehouses.code"))
    # TUẤN 24/12/2026: "Chuyển yêu cầu sang kho X" giao YC cho thủ kho X; trống = chưa chuyển, kho có hàng tự thấy.
    routed_warehouse_code: Mapped[str | None] = mapped_column(ForeignKey("warehouses.code"))
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey("stock_docs.id"))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {"version_id_col": version}


class EquipmentCustody(Base):
    """KT4: lịch sử nhận và bàn giao máy khách, tách khỏi tồn kho công ty."""
    __tablename__ = 'equipment_custody'
    __table_args__ = (
        CheckConstraint("location in ('TAI_KHACH','THO_GIU','KHO_KY_THUAT','DOI_TAC')", name='ck_custody_location'),
        CheckConstraint("(location = 'THO_GIU') = (holder_id is not null)", name='ck_custody_holder'),
        CheckConstraint("location <> 'DOI_TAC' or btrim(partner_name) <> ''", name='ck_custody_partner'),
        CheckConstraint("status in ('CHO_NHAN','DA_NHAN','DA_HUY')", name='ck_custody_status'),
        CheckConstraint("accessories <@ ARRAY['DAY_NGUON','KHAY_GIAY','HOP_MUC','DAY_USB','KHAC']::varchar[]", name='ck_custody_accessories'),
        CheckConstraint("(status = 'CHO_NHAN' and confirmed_by is null and confirmed_at is null) or (status <> 'CHO_NHAN' and confirmed_by is not null and confirmed_at is not null)", name='ck_custody_confirmation'),
        Index('uq_custody_pending_serial', 'serial', unique=True, postgresql_where=text("status = 'CHO_NHAN'")),
        Index('ix_custody_serial_id', 'serial', 'id'),
        Index('ix_custody_ticket_id', 'ticket_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    serial: Mapped[str] = mapped_column(ForeignKey('equipment.serial'))
    ticket_id: Mapped[int] = mapped_column(ForeignKey('service_tickets.id'))
    location: Mapped[str] = mapped_column(String(16))
    holder_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    partner_name: Mapped[str] = mapped_column(String(300), default='')
    expected_back: Mapped[date | None] = mapped_column(Date)
    accessories: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    accessories_note: Mapped[str] = mapped_column(Text, default='')
    condition_note: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(8))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {'version_id_col': version}


class FormSubmission(Base):
    __tablename__ = "form_submissions"
    __table_args__ = (
        CheckConstraint("status in ('DANG_XU_LY','XONG')", name="ck_form_submissions_status"),
        CheckConstraint("(status = 'DANG_XU_LY' and finished_at is null and result_url = '') or (status = 'XONG' and finished_at is not null and result_url <> '')",
                        name="ck_form_submissions_result"),
        Index("ix_form_submissions_created_at", "created_at"),
    )

    key: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    result_url: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StockReservation(Base):
    __tablename__ = 'stock_reservations'
    __table_args__ = (
        # 0073: không khóa ngoại tới dòng đơn; đơn mở lại để sửa phải thay được dòng mà lịch sử giữ hàng vẫn còn.
        CheckConstraint('qty > 0', name='ck_stock_reservations_qty'),
        CheckConstraint("status <> 'DA_NHA' or length(trim(reason)) > 0", name='ck_stock_reservations_release_reason'),
        CheckConstraint("status in ('GIU','DA_XUAT','DA_NHA')", name='ck_stock_reservations_status'),
        CheckConstraint("(status = 'GIU' and closed_by is null and closed_at is null) or "
                        "(status <> 'GIU' and closed_by is not null and closed_at is not null)", name='ck_stock_reservations_closed'),
        Index('ix_stock_reservations_active_stock','warehouse_code','product_code', postgresql_where=text("status = 'GIU'")),
        Index('uq_stock_reservations_active_line','order_id','order_line_id','warehouse_code',unique=True, postgresql_where=text("status = 'GIU'")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'))
    order_line_id: Mapped[int] = mapped_column(Integer)
    warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty: Mapped[Decimal] = mapped_column(Numeric(14,3))
    status: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(Text, default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SalesDelivery(Base):
    __tablename__ = 'sales_deliveries'
    __table_args__ = (
        CheckConstraint("status in ('DA_GIAO','DA_HUY')", name='ck_sales_deliveries_status'),
        CheckConstraint('subtotal >= 0 and vat_total >= 0 and total = subtotal + vat_total', name='ck_sales_deliveries_money'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'), index=True)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delivered_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    receiver_name: Mapped[str] = mapped_column(String(200), default='')
    carrier_name: Mapped[str] = mapped_column(String(200), default='', server_default='')
    tracking_code: Mapped[str] = mapped_column(String(100), default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='')
    subtotal: Mapped[int] = mapped_column(BigInteger)
    vat_total: Mapped[int] = mapped_column(BigInteger)
    total: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default='DA_GIAO')
    void_reason: Mapped[str] = mapped_column(Text, default='')
    voided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list['SalesDeliveryLine']] = relationship(order_by='SalesDeliveryLine.order_line_no', cascade='all, delete-orphan')
    __mapper_args__ = {'version_id_col': version}


class SalesDeliverySerial(Base):
    """Immutable enrollment history; snapshots support voids without altering stock."""
    __tablename__ = 'sales_delivery_serials'
    __table_args__ = (UniqueConstraint('delivery_id','serial',name='uq_sales_delivery_serials_delivery_serial'),
        ForeignKeyConstraint(['delivery_id','order_line_id'],['sales_delivery_lines.delivery_id','sales_delivery_lines.order_line_no']),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey('sales_deliveries.id'), index=True)
    order_line_id: Mapped[int] = mapped_column(Integer)
    serial: Mapped[str] = mapped_column(ForeignKey('equipment.serial'), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_equipment: Mapped[bool] = mapped_column(Boolean)
    equipment_before: Mapped[dict | None] = mapped_column(JSONB)
    equipment_after: Mapped[dict] = mapped_column(JSONB)


class SalesDeliveryLine(Base):
    __tablename__ = 'sales_delivery_lines'
    __table_args__ = (
        ForeignKeyConstraint(['order_id','order_line_no'], ['sales_order_lines.order_id','sales_order_lines.line_no']),
        CheckConstraint('qty > 0', name='ck_sales_delivery_lines_qty'),
        CheckConstraint('amount >= 0 and vat_amount >= 0', name='ck_sales_delivery_lines_money'),
    )
    delivery_id: Mapped[int] = mapped_column(ForeignKey('sales_deliveries.id'), primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'))
    order_line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(14,3))
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    warehouse_code: Mapped[str | None] = mapped_column(ForeignKey('warehouses.code'))
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'))


class SalesDeliveryAttempt(Base):
    __tablename__ = 'sales_delivery_attempts'
    __table_args__ = (
        CheckConstraint("result = 'KHONG_GIAO_DUOC'", name='ck_sales_delivery_attempts_result'),
        CheckConstraint("reason in ('KHACH_VANG','KHACH_TU_CHOI','SAI_DIA_CHI','HEN_LAI','KHAC','DE_NGHI_HUY')", name='ck_sales_delivery_attempts_reason'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'), index=True)
    assignee_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    result: Mapped[str] = mapped_column(String(20), default='KHONG_GIAO_DUOC')
    reason: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SalesReturn(Base):
    __tablename__ = 'sales_returns'
    __table_args__ = (
        CheckConstraint("status in ('DA_NHAN','DA_HUY')", name='ck_sales_returns_status'),
        CheckConstraint('subtotal >= 0 and vat_total >= 0 and total = subtotal + vat_total', name='ck_sales_returns_money'),
        CheckConstraint('length(trim(reason)) > 0', name='ck_sales_returns_reason'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'), index=True)
    returned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    reason: Mapped[str] = mapped_column(Text)
    subtotal: Mapped[int] = mapped_column(BigInteger, default=0)
    vat_total: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default='DA_NHAN')
    void_reason: Mapped[str] = mapped_column(Text, default='')
    voided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list['SalesReturnLine']] = relationship(cascade='all, delete-orphan', order_by='SalesReturnLine.line_no')
    __mapper_args__ = {'version_id_col': version}


class SalesReturnLine(Base):
    __tablename__ = 'sales_return_lines'
    __table_args__ = (
        ForeignKeyConstraint(['order_id','order_line_no'], ['sales_order_lines.order_id','sales_order_lines.line_no']),
        ForeignKeyConstraint(['delivery_id','order_line_no'], ['sales_delivery_lines.delivery_id','sales_delivery_lines.order_line_no']),
        CheckConstraint('qty > 0', name='ck_sales_return_lines_qty'),
        CheckConstraint("condition in ('TOT','LOI')", name='ck_sales_return_lines_condition'),
        CheckConstraint('amount >= 0 and vat_amount >= 0 and unit_cost >= 0 and cost_amount >= 0', name='ck_sales_return_lines_money'),
    )
    return_id: Mapped[int] = mapped_column(ForeignKey('sales_returns.id'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('sales_orders.id'))
    order_line_no: Mapped[int] = mapped_column(Integer)
    serials: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list, server_default='{}')
    delivery_id: Mapped[int] = mapped_column(ForeignKey('sales_deliveries.id'))
    qty: Mapped[Decimal] = mapped_column(Numeric(14,3))
    condition: Mapped[str] = mapped_column(String(3))
    warehouse_code: Mapped[str | None] = mapped_column(ForeignKey('warehouses.code'))
    amount: Mapped[int] = mapped_column(BigInteger)
    vat_amount: Mapped[int] = mapped_column(BigInteger)
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    cost_amount: Mapped[int] = mapped_column(BigInteger)
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'))


class SalesRefund(Base):
    __tablename__ = 'sales_refunds'
    __table_args__ = (
        CheckConstraint("status in ('CHO_DUYET','DA_CHI','TU_CHOI')", name='ck_sales_refunds_status'),
        CheckConstraint("method in ('TIEN_MAT','CHUYEN_KHOAN')", name='ck_sales_refunds_method'),
        CheckConstraint('amount > 0', name='ck_sales_refunds_amount'),
        CheckConstraint('length(trim(reason)) > 0', name='ck_sales_refunds_reason'),
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())  # 0126 cổng ONE
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    method: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default='CHO_DUYET')
    requested_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cash_doc_id: Mapped[int | None] = mapped_column(ForeignKey('cash_docs.id'))
    version: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {'version_id_col': version}


class TechnicianReturn(Base):
    """Yêu cầu trả hàng tốt từ kho thợ, chỉ thủ kho xác nhận ghi CK."""
    __tablename__ = 'technician_returns'
    __table_args__ = (
        CheckConstraint("status in ('CHO_NHAN','DA_NHAN','DA_HUY')", name='ck_technician_returns_status'),
        CheckConstraint("(status = 'DA_HUY') = (btrim(void_reason) <> '')", name='ck_technician_returns_reason'),
        CheckConstraint("warehouse_code <> to_warehouse_code", name='ck_technician_returns_warehouse'),
        Index('ix_technician_returns_queue', 'status', 'created_at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'), index=True)
    technician_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    to_warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    status: Mapped[str] = mapped_column(String(8), default='CHO_NHAN')
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    defect_stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    note: Mapped[str] = mapped_column(Text, default='')
    void_reason: Mapped[str] = mapped_column(Text, default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    received_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list['TechnicianReturnLine']] = relationship(order_by='TechnicianReturnLine.line_no')
    __mapper_args__ = {'version_id_col': version}


class TechnicianReturnLine(Base):
    __tablename__ = 'technician_return_lines'
    __table_args__ = (
        CheckConstraint('qty > 0', name='ck_technician_return_lines_qty'),
        CheckConstraint('received_qty is null or (received_qty >= 0 and received_qty <= qty)', name='ck_technician_return_lines_received'),
        UniqueConstraint('return_id', 'product_code', 'condition', name='uq_technician_return_line_condition'),
        CheckConstraint("condition in ('TOT','HU_HONG')", name='ck_technician_return_condition'),
        CheckConstraint("(condition = 'TOT' and damage_reason = '') or (condition = 'HU_HONG' and length(btrim(damage_reason)) >= 3)", name='ck_technician_return_damage_reason'),
        CheckConstraint("received_condition in ('TOT','HU_HONG')", name='ck_technician_return_received_condition'),
        CheckConstraint("(received_qty is null) = (received_condition is null)", name='ck_technician_return_received_state'),
        CheckConstraint("(received_condition is distinct from 'HU_HONG' and received_damage_reason = '') or (received_condition = 'HU_HONG' and length(btrim(received_damage_reason)) >= 3)", name='ck_technician_return_received_reason'),
    )
    return_id: Mapped[int] = mapped_column(ForeignKey('technician_returns.id'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    received_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    condition: Mapped[str] = mapped_column(String(8), default='TOT', server_default='TOT')
    damage_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    received_condition: Mapped[str | None] = mapped_column(String(8))
    received_damage_reason: Mapped[str] = mapped_column(Text, default='', server_default='')


class PendingItem(Base):
    """Hồ sơ đi kèm sổ kho LOI; không tự thay đổi tồn."""
    __tablename__ = 'pending_items'
    __table_args__ = (
        CheckConstraint('qty_in > 0',name='ck_pending_items_qty_in'),
        CheckConstraint('qty_left >= 0 and qty_left <= qty_in',name='ck_pending_items_qty_left'),
        CheckConstraint('unit_cost >= 0',name='ck_pending_items_cost'),
        CheckConstraint("group_code in ('HANG_LOI','CHO_BH_NCC','THANH_LY','THU_HOI','CHUA_PHAN_LOAI')",name='ck_pending_items_group'),
        CheckConstraint("source in ('THU_HOI','THO_BAO_HU','KHACH_TRA','CHUYEN_TAY','KIEM_KE','TON_CU')",name='ck_pending_items_source'),
        CheckConstraint("(status='DANG_CHO' and qty_left>0) or (status in ('XONG','DA_HUY') and qty_left=0)",name='ck_pending_items_status'),
        Index('ix_pending_items_stock','warehouse_code','product_code','status'),
        Index('ix_pending_items_group','group_code','status'),
    )
    id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    number: Mapped[str] = mapped_column(Text,unique=True)
    warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty_in: Mapped[Decimal] = mapped_column(Numeric(14,3))
    qty_left: Mapped[Decimal] = mapped_column(Numeric(14,3))
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    group_code: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[str] = mapped_column(Text,default='')
    stock_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'))
    supplier_code: Mapped[str | None] = mapped_column(ForeignKey('suppliers.code'))
    reason: Mapped[str] = mapped_column(Text,default='')
    entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    status: Mapped[str] = mapped_column(Text,default='DANG_CHO')
    version: Mapped[int] = mapped_column(Integer,default=1)
    __mapper_args__ = {'version_id_col': version}


class PendingDisposition(Base):
    __tablename__='pending_dispositions'
    __table_args__=(
        CheckConstraint("kind in ('SUA_XONG','GUI_NCC','NCC_TRA_VE','NCC_KHONG_NHAN','HUY','TRA_NCC','THANH_LY')",name='ck_pending_dispositions_kind'),
        CheckConstraint("status in ('CHO_DUYET','DA_GHI','TU_CHOI','DA_HUY')",name='ck_pending_dispositions_status'),
        CheckConstraint('qty>0',name='ck_pending_dispositions_qty'),
        CheckConstraint('cost_value>=0',name='ck_pending_dispositions_cost'),
        CheckConstraint('amount>=0 and vat_amount>=0 and total=amount+vat_amount and vat_rate in (0,5,8,10)',name='ck_pending_dispositions_money'),
        CheckConstraint("(kind='THANH_LY') = (delivery_id is not null and order_line_no is not null)",name='ck_pending_dispositions_delivery'),
        Index('ix_pending_dispositions_item_status','item_id','status'),
    )
    id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    number: Mapped[str]=mapped_column(Text,unique=True)
    item_id: Mapped[int]=mapped_column(ForeignKey('pending_items.id'))
    kind: Mapped[str]=mapped_column(Text)
    qty: Mapped[Decimal]=mapped_column(Numeric(14,3))
    to_warehouse_code: Mapped[str | None]=mapped_column(ForeignKey('warehouses.code'))
    supplier_code: Mapped[str | None]=mapped_column(ForeignKey('suppliers.code'))
    stock_doc_id: Mapped[int | None]=mapped_column(ForeignKey('stock_docs.id'),unique=True)
    cost_value: Mapped[int]=mapped_column(BigInteger,default=0)
    status: Mapped[str]=mapped_column(Text,default='CHO_DUYET')
    reason: Mapped[str]=mapped_column(Text,default='')
    requested_by: Mapped[int]=mapped_column(ForeignKey('users.id'))
    requested_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),server_default=func.now())
    decided_by: Mapped[int | None]=mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str]=mapped_column(Text,default='')
    void_reason: Mapped[str]=mapped_column(Text,default='')
    version: Mapped[int]=mapped_column(Integer,default=1)
    voided_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True))
    amount: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    vat_rate: Mapped[int]=mapped_column(Integer,default=0,server_default='0')
    vat_amount: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    total: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    delivery_id: Mapped[int | None]=mapped_column(ForeignKey('sales_deliveries.id'),index=True)
    order_line_no: Mapped[int | None]=mapped_column(Integer)
    __mapper_args__={'version_id_col':version}


class PendingItemMove(Base):
    __tablename__='pending_item_moves'
    __table_args__=(CheckConstraint('qty>0',name='ck_pending_item_moves_qty'),UniqueConstraint('disposition_id','item_id',name='uq_pending_item_moves_disposition_item'),)
    id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    item_id: Mapped[int]=mapped_column(ForeignKey('pending_items.id'))
    disposition_id: Mapped[int]=mapped_column(ForeignKey('pending_dispositions.id'))
    stock_doc_id: Mapped[int]=mapped_column(ForeignKey('stock_docs.id'))
    qty: Mapped[Decimal]=mapped_column(Numeric(14,3))


class Employee(Base):
    __tablename__ = 'employees'
    __table_args__ = (
        CheckConstraint("position in ('Kỹ thuật','Kinh doanh','Kho','Kế toán','Điều phối','Lễ tân','Quản lý','Khác')", name='ck_employees_position'),
        CheckConstraint('end_date is null or end_date >= start_date', name='ck_employees_dates'),
        CheckConstraint("id_number = '' or id_number ~ '^([0-9]{9}|[0-9]{12})$'", name='ck_employees_id_number'),
        Index('uq_employees_id_number', 'id_number', unique=True, postgresql_where=text("id_number <> ''")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), unique=True, nullable=False)
    position: Mapped[str] = mapped_column(Text)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    birth_date: Mapped[date | None] = mapped_column(Date)
    id_number: Mapped[str] = mapped_column(Text, default='', server_default='')
    id_issued_on: Mapped[date | None] = mapped_column(Date)
    address: Mapped[str] = mapped_column(Text, default='', server_default='')
    emergency_name: Mapped[str] = mapped_column(Text, default='', server_default='')
    emergency_phone: Mapped[str] = mapped_column(Text, default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    __mapper_args__ = {'version_id_col': version}


class EmployeePay(Base):
    __tablename__ = 'employee_pay'
    __table_args__ = (CheckConstraint("bank_account = '' or bank_account ~ '^[0-9]{6,20}$'", name='ck_employee_pay_bank_account'),)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employees.id'), primary_key=True)
    bank_name: Mapped[str] = mapped_column(Text, default='', server_default='')
    bank_account: Mapped[str] = mapped_column(Text, default='', server_default='')
    bank_holder: Mapped[str] = mapped_column(Text, default='', server_default='')
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {'version_id_col': version}


class EmployeeSalaryVersion(Base):
    __tablename__ = 'employee_salary_versions'
    __table_args__ = (
        CheckConstraint('base_salary between 0 and 1000000000000 and meal_allowance between 0 and 1000000000000 and fuel_allowance between 0 and 1000000000000 and phone_allowance between 0 and 1000000000000 and other_allowance between 0 and 1000000000000', name='ck_employee_salary_money'),
        CheckConstraint('standard_days between 1 and 31', name='ck_employee_salary_days'),
        CheckConstraint("length(trim(reason)) > 0", name='ck_employee_salary_reason'),
        Index('uq_employee_salary_effective', 'employee_id', 'effective_from', unique=True, postgresql_where=text('replaced_at is null')),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employees.id'))
    effective_from: Mapped[date] = mapped_column(Date)
    base_salary: Mapped[int] = mapped_column(BigInteger)
    meal_allowance: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    fuel_allowance: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    phone_allowance: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    other_allowance: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    standard_days: Mapped[Decimal] = mapped_column(Numeric(4,1), default=26, server_default='26')
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    replaces_id: Mapped[int | None] = mapped_column(ForeignKey('employee_salary_versions.id'))
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AttendanceRequest(Base):
    __tablename__ = 'attendance_requests'
    __table_args__ = (
        CheckConstraint("kind in ('BO_SUNG_VAO','BO_SUNG_RA','NGHI_PHEP','NGHI_KHONG_LUONG')", name='ck_attendance_request_kind'),
        CheckConstraint("status in ('CHO_DUYET','DA_DUYET','TU_CHOI','DA_HUY')", name='ck_attendance_request_status'),
        CheckConstraint("part in ('CA_NGAY','SANG','CHIEU')", name='ck_attendance_request_part'),
        CheckConstraint("(kind in ('BO_SUNG_VAO','BO_SUNG_RA') and punch_at is not null and from_date is null and to_date is null) or (kind in ('NGHI_PHEP','NGHI_KHONG_LUONG') and punch_at is null and from_date is not null and to_date is not null and from_date <= to_date and (part='CA_NGAY' or from_date=to_date))", name='ck_attendance_request_dates'),
        CheckConstraint('length(trim(reason)) > 0', name='ck_attendance_request_reason'),
        Index('ix_attendance_request_queue', 'status', 'created_at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    kind: Mapped[str] = mapped_column(Text)
    punch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    from_date: Mapped[date | None] = mapped_column(Date)
    to_date: Mapped[date | None] = mapped_column(Date)
    part: Mapped[str] = mapped_column(Text, default='CA_NGAY', server_default='CA_NGAY')
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default='CHO_DUYET', server_default='CHO_DUYET')
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {'version_id_col': version}


class AttendancePunch(Base):
    __tablename__ = 'attendance_punches'
    __table_args__ = (
        CheckConstraint("kind in ('IN','OUT')", name='ck_attendance_punch_kind'),
        CheckConstraint("source in ('APP','BO_SUNG','TU_DONG') and ((source in ('APP','TU_DONG') and request_id is null) or (source='BO_SUNG' and request_id is not null))", name='ck_attendance_punch_source'),
        CheckConstraint('(lat is null and lng is null) or (lat is not null and lng is not null and lat between -90 and 90 and lng between -180 and 180)', name='ck_attendance_punch_location'),
        CheckConstraint('accuracy_m is null or accuracy_m >= 0', name='ck_attendance_punch_accuracy'),
        Index('ix_attendance_punch_user_at','user_id','at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    kind: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lat: Mapped[Decimal | None] = mapped_column(Numeric(10,7))
    lng: Mapped[Decimal | None] = mapped_column(Numeric(10,7))
    accuracy_m: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(Text)
    request_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_requests.id'), unique=True)
    off_hours: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AttendanceHoliday(Base):
    __tablename__ = 'attendance_holidays'
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    name: Mapped[str] = mapped_column(Text)


class AttendanceMonthLock(Base):
    __tablename__ = 'attendance_month_locks'
    __table_args__ = (CheckConstraint('extract(day from month) = 1', name='ck_attendance_lock_month'),)
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    locked_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    unlocked_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unlock_reason: Mapped[str] = mapped_column(Text, default='', server_default='')


class KpiTarget(Base):
    __tablename__ = 'kpi_targets'
    __table_args__ = (
        CheckConstraint('extract(day from month) = 1', name='ck_kpi_target_month'),
        CheckConstraint('target >= 0', name='ck_kpi_target_value'),
        Index('uq_kpi_target_person', 'month', 'user_id', 'metric_key', unique=True, postgresql_where=text('user_id is not null')),
        Index('uq_kpi_target_common', 'month', 'metric_key', unique=True, postgresql_where=text('user_id is null')),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    month: Mapped[date] = mapped_column(Date)
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    metric_key: Mapped[str] = mapped_column(String(48))
    target: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    set_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class ProductionOrder(Base):
    __tablename__ = 'production_orders'
    __table_args__ = (
        CheckConstraint("kind in ('DO_MUC','TAN_TRANG','LAP_RAP')", name='ck_production_kind'),
        CheckConstraint("status in ('MOI','DANG_LAM','HOAN_THANH','DA_NHAP','DA_HUY')", name='ck_production_status'),
        CheckConstraint('qty_plan>0 and qty_good>=0 and qty_scrap>=0 and qty_good+qty_scrap<=qty_plan', name='ck_production_qty'),
        CheckConstraint('material_cost>=0 and unit_cost>=0', name='ck_production_cost'),
        CheckConstraint("status not in ('HOAN_THANH','DA_NHAP') or px_doc_id is not null or length(trim(no_material_reason))>0", name='ck_production_px'),
        CheckConstraint("status<>'DA_NHAP' or pn_doc_id is not null", name='ck_production_pn'),
        CheckConstraint("status<>'DA_HUY' or length(trim(void_reason))>0", name='ck_production_void'),
        Index('ix_production_technician_status', 'technician_id', 'status'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(24), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty_plan: Mapped[int] = mapped_column(Integer)
    qty_good: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    qty_scrap: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    technician_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    from_warehouse_code: Mapped[str | None] = mapped_column(ForeignKey('warehouses.code'))
    to_warehouse_code: Mapped[str] = mapped_column(ForeignKey('warehouses.code'))
    status: Mapped[str] = mapped_column(String(16), default='MOI', server_default='MOI')
    px_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    pn_doc_id: Mapped[int | None] = mapped_column(ForeignKey('stock_docs.id'), unique=True)
    material_cost: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    unit_cost: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    # SX2: thợ hoàn thành không xuất vật tư thì ghi lý do; px_doc_id trống, giá vốn 0.
    no_material_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}
    lines: Mapped[list['ProductionOrderLine']] = relationship(order_by='ProductionOrderLine.line_no', cascade='all, delete-orphan')
    # SX2: nhiều thành phẩm; product_code/qty_* trên phiếu = mã đầu tiên và tổng các dòng.
    outputs: Mapped[list['ProductionOutput']] = relationship(order_by='ProductionOutput.line_no', cascade='all, delete-orphan')


class ProductionOrderLine(Base):
    __tablename__ = 'production_order_lines'
    __table_args__ = (CheckConstraint('qty_plan>=0 and qty_used>=0', name='ck_production_line_qty'),)
    order_id: Mapped[int] = mapped_column(ForeignKey('production_orders.id'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty_plan: Mapped[Decimal] = mapped_column(Numeric(14,3), default=0, server_default='0')
    qty_used: Mapped[Decimal] = mapped_column(Numeric(14,3), default=0, server_default='0')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')


class ProductionOutput(Base):
    __tablename__ = 'production_outputs'
    __table_args__ = (CheckConstraint('qty_plan>0 and qty_good>=0 and qty_scrap>=0 and qty_good+qty_scrap<=qty_plan and unit_cost>=0', name='ck_production_output_qty'),
                      UniqueConstraint('order_id', 'product_code', name='uq_production_output_product'))
    order_id: Mapped[int] = mapped_column(ForeignKey('production_orders.id'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_code: Mapped[str] = mapped_column(ForeignKey('products.code'))
    qty_plan: Mapped[int] = mapped_column(Integer)
    qty_good: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    qty_scrap: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    unit_cost: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')


class CommissionRule(Base):
    __tablename__ = 'commission_rules'
    __table_args__ = (
        CheckConstraint("target in ('KINH_DOANH','THO')",name='ck_commission_rule_target'),
        CheckConstraint('pct between 0 and 50 and fixed_amount >= 0',name='ck_commission_rule_money'),
        CheckConstraint("target <> 'KINH_DOANH' or (fixed_amount=0 and service_kind is null)",name='ck_commission_rule_sales'),
        CheckConstraint("length(trim(reason))>0",name='ck_commission_rule_reason'),
        CheckConstraint(_in('service_kind',(*SERVICE_KINDS,'SAN_XUAT','GIAO_DON','CHUYEN_MAY')),name='ck_commission_rule_kind'),
        Index('uq_commission_rule_effective','target',text('coalesce(user_id,0)'),text("coalesce(service_kind,'')"),'effective_from',unique=True,postgresql_where=text('replaced_at is null')),
    )
    id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    target: Mapped[str] = mapped_column(String(16))
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    service_kind: Mapped[str | None] = mapped_column(String(24))
    pct: Mapped[Decimal] = mapped_column(Numeric(5,2))
    fixed_amount: Mapped[int] = mapped_column(BigInteger)
    effective_from: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())
    replaces_id: Mapped[int | None] = mapped_column(ForeignKey('commission_rules.id'),unique=True)
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CommissionMonth(Base):
    __tablename__ = 'commission_months'
    __table_args__ = (CheckConstraint('extract(day from month)=1',name='ck_commission_month_first'),)
    month: Mapped[date] = mapped_column(Date,primary_key=True)
    locked_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    total: Mapped[int] = mapped_column(BigInteger)


# Mỗi nguồn hoa hồng trỏ đúng một chứng từ; GIAO_DON = lần thợ giao đơn bán.
# NHAN_MAY / TRA_MAY = chuyến thợ đi nhận máy về xưởng / đi trả máy (TUẤN 30/11/2026), gắn phiếu đầu của chuyến.
LINE_SOURCE_CHECK=("(source='DON_BAN' and order_id is not null and ticket_id is null and production_id is null and delivery_id is null)"
    " or (source='PHIEU_DV' and ticket_id is not null and order_id is null and production_id is null and delivery_id is null)"
    " or (source='PHIEU_SX' and production_id is not null and order_id is null and ticket_id is null and delivery_id is null)"
    " or (source='GIAO_DON' and delivery_id is not null and order_id is null and ticket_id is null and production_id is null)"
    " or (source in ('NHAN_MAY','TRA_MAY') and ticket_id is not null and order_id is null and production_id is null and delivery_id is null)"
    " or (source='DIEU_CHINH' and order_id is null and ticket_id is null and production_id is null and delivery_id is null and length(trim(note))>0)")


class CommissionLine(Base):
    __tablename__ = 'commission_lines'
    __table_args__ = (
        CheckConstraint('extract(day from month)=1',name='ck_commission_line_month'),
        CheckConstraint(LINE_SOURCE_CHECK,name='ck_commission_line_source'),
        CheckConstraint('pct between 0 and 50 and fixed_amount>=0 and paid_ratio between 0 and 1',name='ck_commission_line_values'),
        CheckConstraint('amount=entitled-previous and amount<>0',name='ck_commission_line_amount'),
        Index('uq_commission_line_order','month','order_id',unique=True,postgresql_where=text("source='DON_BAN'")),
        Index('uq_commission_line_ticket','month','ticket_id',unique=True,postgresql_where=text("source='PHIEU_DV'")),
        Index('uq_commission_line_production','month','production_id',unique=True,postgresql_where=text("source='PHIEU_SX'")),
        Index('uq_commission_line_delivery','month','delivery_id',unique=True,postgresql_where=text("source='GIAO_DON'")),
        Index('uq_commission_line_nhan_may','month','ticket_id',unique=True,postgresql_where=text("source='NHAN_MAY'")),
        Index('uq_commission_line_tra_may','month','ticket_id',unique=True,postgresql_where=text("source='TRA_MAY'")),
        Index('ix_commission_line_user_month','user_id','month'),
    )
    id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    month: Mapped[date] = mapped_column(Date)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    source: Mapped[str] = mapped_column(String(16))
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    production_id: Mapped[int | None] = mapped_column(ForeignKey('production_orders.id'))
    delivery_id: Mapped[int | None] = mapped_column(ForeignKey('sales_deliveries.id'))
    rule_id: Mapped[int | None] = mapped_column(ForeignKey('commission_rules.id'))
    base: Mapped[int] = mapped_column(BigInteger)
    pct: Mapped[Decimal] = mapped_column(Numeric(5,2))
    fixed_amount: Mapped[int] = mapped_column(BigInteger)
    paid_ratio: Mapped[Decimal] = mapped_column(Numeric(7,6))
    entitled: Mapped[int] = mapped_column(BigInteger)
    previous: Mapped[int] = mapped_column(BigInteger)
    amount: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str] = mapped_column(Text,default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())


class PayrollInput(Base):
    __tablename__='payroll_inputs'
    __table_args__=(CheckConstraint('extract(day from month)=1',name='ck_payroll_input_month'),
        CheckConstraint('bonus>=0 and social_insurance>=0 and income_tax>=0 and other_deduction>=0',name='ck_payroll_input_values'))
    month: Mapped[date]=mapped_column(Date,primary_key=True)
    employee_id: Mapped[int]=mapped_column(ForeignKey('employees.id'),primary_key=True)
    bonus: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    social_insurance: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    income_tax: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    other_deduction: Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
    note: Mapped[str]=mapped_column(Text,default='',server_default='')
    version: Mapped[int]=mapped_column(Integer,default=1,server_default='1')
    updated_by: Mapped[int]=mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    __mapper_args__={'version_id_col':version}


class PayrollMonth(Base):
    __tablename__='payroll_months'
    __table_args__=(CheckConstraint('extract(day from month)=1',name='ck_payroll_month_first'),)
    month: Mapped[date]=mapped_column(Date,primary_key=True)
    approved_by: Mapped[int]=mapped_column(ForeignKey('users.id'))
    approved_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    total_net: Mapped[int]=mapped_column(BigInteger)


class PayrollLine(Base):
    __tablename__='payroll_lines'
    __table_args__=(UniqueConstraint('month','employee_id',name='uq_payroll_line_employee'),
        CheckConstraint('extract(day from month)=1',name='ck_payroll_line_month'),
        CheckConstraint('net>=0 and cong>=0',name='ck_payroll_line_values'),
        CheckConstraint('gross=base_pay+allowances+commission+bonus',name='ck_payroll_line_gross'),
        CheckConstraint('net=gross-advance-social_insurance-income_tax-other_deduction',name='ck_payroll_line_net'),
        CheckConstraint("(paid_at is null and paid_by is null and cash_doc_id is null) or (paid_at is not null and paid_by is not null and ((net=0 and cash_doc_id is null) or (net>0 and cash_doc_id is not null)))",name='ck_payroll_line_paid'))
    id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    month: Mapped[date]=mapped_column(Date)
    employee_id: Mapped[int]=mapped_column(ForeignKey('employees.id'))
    user_id: Mapped[int]=mapped_column(ForeignKey('users.id'))
    salary_version_id: Mapped[int]=mapped_column(ForeignKey('employee_salary_versions.id'))
    base_salary: Mapped[int]=mapped_column(BigInteger)
    standard_days: Mapped[Decimal]=mapped_column(Numeric(4,1))
    cong: Mapped[Decimal]=mapped_column(Numeric(5,1))
    base_pay: Mapped[int]=mapped_column(BigInteger)
    allowances: Mapped[int]=mapped_column(BigInteger)
    commission: Mapped[int]=mapped_column(BigInteger)
    bonus: Mapped[int]=mapped_column(BigInteger)
    advance: Mapped[int]=mapped_column(BigInteger)
    social_insurance: Mapped[int]=mapped_column(BigInteger)
    income_tax: Mapped[int]=mapped_column(BigInteger)
    other_deduction: Mapped[int]=mapped_column(BigInteger)
    gross: Mapped[int]=mapped_column(BigInteger)
    net: Mapped[int]=mapped_column(BigInteger)
    note: Mapped[str]=mapped_column(Text,default='')
    paid_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True))
    paid_by: Mapped[int | None]=mapped_column(ForeignKey('users.id'))
    cash_doc_id: Mapped[int | None]=mapped_column(ForeignKey('cash_docs.id'),unique=True)


class SalaryAdvance(Base):
    __tablename__='salary_advances'
    __table_args__=(CheckConstraint('amount>0',name='ck_salary_advance_amount'),
        CheckConstraint("status in ('CHO_DUYET','DA_DUYET','TU_CHOI','DA_HUY','DA_CHI')",name='ck_salary_advance_status'),
        CheckConstraint("length(trim(reason))>0",name='ck_salary_advance_reason'),
        CheckConstraint("(status='DA_CHI' and cash_doc_id is not null and paid_at is not null and paid_by is not null) or (status<>'DA_CHI' and cash_doc_id is null and paid_at is null and paid_by is null and payroll_line_id is null)",name='ck_salary_advance_paid'),
        Index('ix_salary_advance_user_status','user_id','status'))
    id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    number: Mapped[str]=mapped_column(String(32),unique=True)
    user_id: Mapped[int]=mapped_column(ForeignKey('users.id'))
    employee_id: Mapped[int]=mapped_column(ForeignKey('employees.id'))
    amount: Mapped[int]=mapped_column(BigInteger)
    reason: Mapped[str]=mapped_column(Text)
    status: Mapped[str]=mapped_column(String(16),default='CHO_DUYET')
    requested_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None]=mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str]=mapped_column(Text,default='')
    paid_by: Mapped[int | None]=mapped_column(ForeignKey('users.id'))
    paid_at: Mapped[datetime | None]=mapped_column(DateTime(timezone=True))
    cash_doc_id: Mapped[int | None]=mapped_column(ForeignKey('cash_docs.id'),unique=True)
    payroll_line_id: Mapped[int | None]=mapped_column(ForeignKey('payroll_lines.id'))
    version: Mapped[int]=mapped_column(Integer,default=1,server_default='1')
    __mapper_args__={'version_id_col':version}


class PushKey(Base):
    """Khóa VAPID của máy chủ cho Web Push; tự tạo một lần, sao lưu cùng database."""
    __tablename__ = 'push_keys'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_key: Mapped[str] = mapped_column(Text)
    private_pem: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PushSubscription(Base):
    """Một trình duyệt/điện thoại đã bật thông báo; seen là các việc đã báo (JSON), null = chưa ghi nhớ lần nào."""
    __tablename__ = 'push_subscriptions'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(Text)
    auth: Mapped[str] = mapped_column(Text)
    seen: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EquipmentReport(Base):
    """TUẤN 01/11/2026: thợ không sửa máy đã có, chỉ báo sai thông tin; điều phối sửa rồi đánh dấu đã xử lý."""
    __tablename__ = 'equipment_reports'
    __table_args__ = (CheckConstraint("status in ('MO','DA_XU_LY')", name='ck_equipment_report_status'),
                      CheckConstraint("length(trim(note))>0", name='ck_equipment_report_note'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    serial: Mapped[str] = mapped_column(ForeignKey('equipment.serial', ondelete='CASCADE'), index=True)
    note: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), default='MO', server_default='MO')
    reported_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationRead(Base):
    """Người dùng đã xem thông báo nào (mã việc dạng nhóm:id); chỉ để đánh dấu Mới/Đã xem, không đụng nghiệp vụ."""
    __tablename__ = 'notification_reads'
    __table_args__ = (UniqueConstraint('user_id', 'item_id', name='uq_notification_reads_user_item'),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    item_id: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiKey(Base):
    """Khóa riêng cho từng AI trên máy chủ. Chỉ lưu mã băm; mỗi AI một khóa còn hiệu lực, phạm vi riêng."""
    __tablename__ = 'ai_keys'
    __table_args__ = (Index('uq_ai_keys_active', 'agent', unique=True, postgresql_where=text('revoked_at is null')),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent: Mapped[str] = mapped_column(String(16))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(16)), default=list, server_default='{}')
    prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Khóa có hạn (Dot: 90 ngày, 0117). Trống = không hết hạn như các khóa cũ.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DotPermission(Base):
    """Bảng quyền của Dot (0117): mỗi thao tác một công tắc, giám đốc bật/tắt. Không có dòng = tắt."""
    __tablename__ = 'dot_permissions'
    code: Mapped[str] = mapped_column(String(48), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    updated_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DotRequest(Base):
    """Mỗi yêu cầu ghi của Dot đã chạy xong (0117): gửi lại cùng mã yêu cầu thì trả kết quả cũ, không làm lại."""
    __tablename__ = 'dot_requests'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True)
    action: Mapped[str] = mapped_column(String(48))
    body_hash: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(32))
    response: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    key_id: Mapped[int] = mapped_column(ForeignKey('ai_keys.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiAction(Base):
    """Việc Trợ lý AI đã làm (nhắc, ghi chú, báo cáo) hoặc đề xuất chờ giám đốc duyệt."""
    __tablename__ = 'ai_actions'
    __table_args__ = (Index('ix_ai_actions_status', 'status', 'id'),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(12))
    title: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), index=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    key_id: Mapped[int] = mapped_column(ForeignKey('ai_keys.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(Text, default='', server_default='')


class AwaiUserLink(Base):
    """Cổng AWAI R1 (TUẤN 02/12/2026): mã gắn một nhân viên với trợ lý AWAI. Chỉ lưu mã băm, có hạn, thu hồi được.
    AWAI gửi mã này kèm mỗi yêu cầu; app tự kiểm quyền thật của nhân viên đó, không tin vai trò AWAI tự khai."""
    __tablename__ = 'awai_user_links'
    __table_args__ = (Index('uq_awai_user_links_active', 'user_id', unique=True, postgresql_where=text('revoked_at is null')),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # R2: mã ẩn danh gửi trong phong bì cho AWAI thay vì tên/mã nhân viên; không phải bí mật, đổi khi tạo mã gắn mới.
    subject: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AwaiRequest(Base):
    """Mỗi yêu cầu AWAI một dòng: chống lặp (request_id duy nhất), đếm giới hạn tần suất, lịch sử thao tác AI."""
    __tablename__ = 'awai_requests'
    __table_args__ = (UniqueConstraint('request_id', name='uq_awai_requests_request_id'),
                      Index('ix_awai_requests_key_at', 'key_id', 'created_at'), Index('ix_awai_requests_user_at', 'user_id', 'created_at'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64))
    key_id: Mapped[int] = mapped_column(ForeignKey('ai_keys.id'))
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    tool: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str] = mapped_column(String(32), default='', server_default='')
    rows: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class ZaloChat(Base):
    """Một hội thoại của bot Zalo: người chat riêng hoặc một nhóm."""
    __tablename__ = 'zalo_chats'
    __table_args__ = (UniqueConstraint('chat_id', name='uq_zalo_chats_chat_id'), Index('ix_zalo_chats_last', 'last_message_at', 'id'),
                      CheckConstraint('user_id is null or customer_code is null', name='ck_zalo_chats_one_link'),
                      Index('ix_zalo_chats_one_inquiry', 'one_inquiry_at',
                            postgresql_where=text('one_inquiry_at IS NOT NULL AND one_replied_at IS NULL')))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(64))
    chat_type: Mapped[str] = mapped_column(String(16))
    display_name: Mapped[str] = mapped_column(String(200), default='', server_default='')
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_text: Mapped[str] = mapped_column(Text, default='', server_default='')
    unread: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    notice_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 0077 Trợ lý Zalo: một hội thoại riêng gắn với một nhân viên hoặc một khách (không cả hai). Chỉ giám đốc gắn.
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))
    linked_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0120 Hộp thư khách đợt 1 (TUẤN 05/12/2026): người đang xử lý thì tự trả lời dừng; khách nhắn ngừng nhận tin.
    ai_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))  # dừng tới khi người bấm trả lại
    ai_paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # dừng có hạn (nhân viên vừa trả lời)
    ai_pause_reason: Mapped[str] = mapped_column(String(200), default='', server_default='')
    ai_paused_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    opt_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0128 (TUẤN 13/12/2026): đã gửi ONE thành khách hỏi lúc nào; đã báo ONE giờ trả lời lúc nào (app/one_khach_hoi.py).
    one_inquiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    one_replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0132 Nhắc xuất hóa đơn (TUẤN duyệt 17/12/2026): nhóm Zalo công việc nhận tin "Cần xuất hóa đơn". Chỉ giám đốc bật.
    invoice_notice: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    # 0141 Trợ lý Zalo đợt 3 (TUẤN duyệt 27/12/2026): nhóm nội bộ, bot trả lời khi được @. Chỉ giám đốc bật.
    bot_answer: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    # 0142 Nhóm Zalo chung (TUẤN 28/12/2026): nhận tin chào 07:30 + đơn bán chốt / phiếu DV mới có số thứ tự. Chỉ giám đốc bật.
    order_feed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))


class ZaloGroupFeed(Base):
    """0142 Nhật ký tin nhóm Zalo chung (app/nhom_don_hang.py): mỗi tin một dòng, khóa duy nhất chống gửi trùng,
    số thứ tự đơn/phiếu theo ngày (tin chào không có số)."""
    __tablename__ = 'zalo_group_feed'
    __table_args__ = (UniqueConstraint('key', name='uq_zalo_group_feed_key'), UniqueConstraint('day', 'seq', name='uq_zalo_group_feed_day_seq'),
                      CheckConstraint("kind in ('CHAO','DON_BAN','DICH_VU','GIAO_THO','XONG','HUY','SANG','SAN_XUAT')", name='ck_zalo_group_feed_kind'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(16))
    day: Mapped[date] = mapped_column(Date)
    seq: Mapped[int | None] = mapped_column(Integer)
    ref_id: Mapped[int | None] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('zalo_messages.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ZaloAutoAction(Base):
    """0120 Nhật ký cổng tự trả lời: mỗi quyết định gửi / chờ duyệt / bỏ qua / chuyển người của máy cho một hội thoại khách.

    `key` duy nhất để chống xử lý trùng: 'tin:<id tin khách>' = mỗi tin khách tối đa một tin tự động, dù nhiều phần cùng xét.
    """
    __tablename__ = 'zalo_auto_actions'
    __table_args__ = (UniqueConstraint('key', name='uq_zalo_auto_actions_key'),
                      CheckConstraint("decision in ('GUI','CHO_DUYET','BO_QUA','CHUYEN_NGUOI','NGUNG_NHAN','NHAN_LAI','LOI','TU_CHOT','TU_GIAO')",
                                      name='ck_zalo_auto_actions_decision'),
                      Index('ix_zalo_auto_actions_chat', 'chat_pk', 'id'), Index('ix_zalo_auto_actions_at', 'created_at'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_pk: Mapped[int] = mapped_column(ForeignKey('zalo_chats.id'))
    message_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_messages.id'))  # tin khách gây ra quyết định
    task: Mapped[str] = mapped_column(String(32))
    decision: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(300), default='', server_default='')
    key: Mapped[str | None] = mapped_column(String(80))
    sent_message_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_messages.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DispatchZaloSent(Base):
    """0078: tin Zalo đã báo điều phối (phiếu cần giao, sắp trễ hẹn, thợ báo trễ); mỗi mốc một tin cho mỗi người."""
    __tablename__ = 'dispatch_zalo_sent'
    __table_args__ = (Index('ix_dispatch_zalo_sent_at', 'sent_at'),)
    mark: Mapped[str] = mapped_column(String(120), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_messages.id'))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ZaloMessage(Base):
    """Một tin nhận (IN) hoặc gửi (OUT) của bot Zalo. Zalo không có lịch sử nên đây là bản lưu duy nhất."""
    __tablename__ = 'zalo_messages'
    __table_args__ = (UniqueConstraint('zalo_message_id', name='uq_zalo_messages_zalo_id'),
                      CheckConstraint("direction in ('IN','OUT')", name='ck_zalo_messages_direction'),
                      Index('ix_zalo_messages_chat', 'chat_pk', 'message_at', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_pk: Mapped[int] = mapped_column(ForeignKey('zalo_chats.id'))
    zalo_message_id: Mapped[str | None] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(3))
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    sender_id: Mapped[str] = mapped_column(String(64), default='', server_default='')
    sender_name: Mapped[str] = mapped_column(String(200), default='', server_default='')
    sent_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    status: Mapped[str] = mapped_column(String(12))
    error: Mapped[str] = mapped_column(Text, default='', server_default='')
    raw: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ZaloTroLy(Base):
    """Cấu hình Trợ lý Zalo, một dòng duy nhất. Mặc định tắt; giám đốc bật trên màn Trợ lý Zalo."""
    __tablename__ = 'zalo_tro_ly'
    __table_args__ = (CheckConstraint('id = 1', name='ck_zalo_tro_ly_one_row'),
                      CheckConstraint("staff_engine in ('api','codex','claude')", name='ck_zalo_tro_ly_staff_engine'),
                      CheckConstraint("auto_ngoai_gio in ('TU_GUI','CHO_DUYET','TAT')", name='ck_zalo_tro_ly_auto_ngoai_gio'),
                      CheckConstraint("auto_tinh_trang in ('TU_GUI','CHO_DUYET','TAT')", name='ck_zalo_tro_ly_auto_tinh_trang'),
                      CheckConstraint("auto_hoi_gia in ('CHO_DUYET','TAT')", name='ck_zalo_tro_ly_auto_hoi_gia'),
                      CheckConstraint("auto_bao_hong in ('TU_GUI','CHO_DUYET','TAT')", name='ck_zalo_tro_ly_auto_bao_hong'),
                      CheckConstraint("auto_nguoi_la in ('TU_GUI','CHO_DUYET','TAT')", name='ck_zalo_tro_ly_auto_nguoi_la'),
                      CheckConstraint("auto_tro_ly_khach in ('TU_GUI','TAT')", name='ck_zalo_tro_ly_auto_tro_ly_khach'),
                      CheckConstraint("auto_ngung_nhan in ('TU_GUI','TAT')", name='ck_zalo_tro_ly_auto_ngung_nhan'),
                      CheckConstraint("auto_chuyen_nguoi in ('TU_GUI','TAT')", name='ck_zalo_tro_ly_auto_chuyen_nguoi'),
                      CheckConstraint('pause_hours between 1 and 168', name='ck_zalo_tro_ly_pause_hours'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    # Đơn nháp khách nhắn được lập dưới tên người này (kinh doanh), để họ kiểm và chốt.
    draft_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    # Ai trả lời nhân viên: api (OpenAI), codex hay claude chạy bằng gói thuê bao trên máy chủ Z2. Khách luôn qua API.
    staff_engine: Mapped[str] = mapped_column(String(8), default='api', server_default='api')
    # Đợt 2 (TUẤN duyệt 06/11/2026): cho bot lập phiếu dịch vụ / mực nháp; tắt thì bot không tạo nháp.
    ticket_drafts: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    # 0083 đợt 3: đọc ảnh nhân viên gửi bằng Codex/Claude trên Z2; hóa đơn NCC thành đơn mua nháp.
    read_images: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    invoice_po: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    # 0084 đợt 4: dòng chuyển khoản ghi trong tin nhắc nợ gửi khách (giám đốc nhập; trống thì tin không có dòng này).
    bank_line: Mapped[str] = mapped_column(Text, default='', server_default='')
    # 0109 Trả lời tự động (TUẤN duyệt mẫu 19/11/2026): công tắc chung (mặc định tắt) + mức cho từng loại tin khách.
    auto_on: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    # 0120 (TUẤN 05/12/2026): mọi việc mặc định TẮT cho cài đặt mới; dòng cấu hình đang có giữ nguyên lựa chọn cũ.
    auto_ngoai_gio: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    role_rights: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))  # 0140: bảng Quyền theo vai trò
    auto_tinh_trang: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    auto_hoi_gia: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')  # tin có giá không bao giờ tự gửi
    auto_bao_hong: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    auto_nguoi_la: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    # 0120 Hộp thư khách đợt 1: Trợ lý Zalo nhắn khách đã gắn; xác nhận ngừng nhận tin; báo khách khi chuyển người.
    auto_tro_ly_khach: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    auto_ngung_nhan: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    auto_chuyen_nguoi: Mapped[str] = mapped_column(String(9), default='TAT', server_default='TAT')
    pause_hours: Mapped[int] = mapped_column(Integer, default=24, server_default='24')  # nhân viên trả lời thì máy dừng bao lâu
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ZaloAgentLog(Base):
    """Một tin đến đã qua Trợ lý Zalo: ai hỏi, AI đã tra gì, trả lời gì, đơn nháp nào, tốn bao nhiêu."""
    __tablename__ = 'zalo_agent_logs'
    __table_args__ = (UniqueConstraint('message_id', name='uq_zalo_agent_logs_message'),
                      CheckConstraint("asker in ('NHAN_VIEN','KHACH','CHUA_GAN')", name='ck_zalo_agent_logs_asker'),
                      Index('ix_zalo_agent_logs_created', 'created_at', 'id'), Index('ix_zalo_agent_logs_chat', 'chat_pk', 'created_at'),
                      Index('ix_zalo_agent_logs_order', 'order_id', postgresql_where=text('order_id is not null')),
                      Index('ix_zalo_agent_logs_purchase_order', 'purchase_order_id', postgresql_where=text('purchase_order_id is not null')))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_pk: Mapped[int] = mapped_column(ForeignKey('zalo_chats.id'))
    message_id: Mapped[int] = mapped_column(ForeignKey('zalo_messages.id'))
    asker: Mapped[str] = mapped_column(String(12))
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))
    question: Mapped[str] = mapped_column(Text, default='', server_default='')
    tools: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')
    answer: Mapped[str] = mapped_column(Text, default='', server_default='')
    result: Mapped[str] = mapped_column(String(16))
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'))
    need_pick: Mapped[str] = mapped_column(Text, default='', server_default='')
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    cost_vnd: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    error: Mapped[str] = mapped_column(Text, default='', server_default='')
    engine: Mapped[str] = mapped_column(String(8), default='', server_default='')  # api / codex / claude đã thực sự trả lời
    # 0083 đợt 3: ảnh nhân viên gửi (đường dẫn trong files_dir), loại ảnh và nội dung AI đọc được; đơn mua nháp từ hóa đơn.
    image_path: Mapped[str] = mapped_column(String(200), default='', server_default='')
    image_kind: Mapped[str] = mapped_column(String(10), default='', server_default='')
    image_read: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    purchase_order_id: Mapped[int | None] = mapped_column(ForeignKey('purchase_orders.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ZaloAiJob(Base):
    """Một lượt hỏi Codex/Claude trên máy chủ Z2 cho Trợ lý Zalo. App ghi câu lệnh, máy Z2 lấy, trả lời; app đọc tiếp."""
    __tablename__ = 'zalo_ai_jobs'
    __table_args__ = (CheckConstraint("engine in ('codex','claude')", name='ck_zalo_ai_jobs_engine'),
                      CheckConstraint("status in ('CHO','DANG','XONG','LOI')", name='ck_zalo_ai_jobs_status'),
                      Index('ix_zalo_ai_jobs_status', 'status', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    log_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_agent_logs.id'))  # 0084: trống = lượt viết lại tin gửi khách
    engine: Mapped[str] = mapped_column(String(8))
    prompt: Mapped[str] = mapped_column(Text)
    image_path: Mapped[str] = mapped_column(String(200), default='', server_default='')  # 0083: ảnh máy Z2 cần đọc
    answer: Mapped[str] = mapped_column(Text, default='', server_default='')
    status: Mapped[str] = mapped_column(String(8), default='CHO', server_default='CHO')
    error: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))



ZALO_DRAFT_STATUSES = ('CHO', 'DA_TAO', 'DA_BO')
ZALO_DRAFT_DROP_REASONS = ('TRUNG', 'KHACH_HUY', 'HIEU_SAI', 'KHAC')


class ZaloTicketDraft(Base):
    """0082: phiếu dịch vụ / mực nháp bot lập từ tin Zalo (TUẤN duyệt 06/11/2026). Không phải phiếu thật:
    không vào điều phối, KPI, báo cáo. Điều phối bấm Tạo phiếu (màn Nhận đơn điền sẵn, tự chọn máy) hoặc Bỏ nháp."""
    __tablename__ = 'zalo_ticket_drafts'
    __table_args__ = (
        UniqueConstraint('message_id', name='uq_zalo_ticket_drafts_message'),
        CheckConstraint(_in('status', ZALO_DRAFT_STATUSES), name='ck_zalo_ticket_drafts_status'),
        CheckConstraint("source in ('NHAN_VIEN','KHACH')", name='ck_zalo_ticket_drafts_source'),
        CheckConstraint("kind is null or kind in ('SUA_TAI_CHO','MANG_VE','MUC_DINH_KY')", name='ck_zalo_ticket_drafts_kind'),
        CheckConstraint("priority in ('KHAN','GAP','THUONG')", name='ck_zalo_ticket_drafts_priority'),
        CheckConstraint("slot is null or slot in ('SANG','CHIEU')", name='ck_zalo_ticket_drafts_slot'),
        CheckConstraint("drop_reason = '' or " + _in('drop_reason', ZALO_DRAFT_DROP_REASONS), name='ck_zalo_ticket_drafts_drop_reason'),
        CheckConstraint("(status = 'DA_TAO') = (ticket_id is not null)", name='ck_zalo_ticket_drafts_ticket'),
        Index('ix_zalo_ticket_drafts_status', 'status', 'created_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    message_id: Mapped[int] = mapped_column(ForeignKey('zalo_messages.id'))
    log_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_agent_logs.id'))
    source: Mapped[str] = mapped_column(String(10))
    sender_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))  # nhân viên nhắn; khách nhắn thì trống
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'), index=True)
    kind: Mapped[str | None] = mapped_column(String(16))
    priority: Mapped[str] = mapped_column(String(8), default='THUONG', server_default='THUONG')
    symptom: Mapped[str] = mapped_column(Text)
    want_date: Mapped[date | None] = mapped_column(Date)
    slot: Mapped[str | None] = mapped_column(String(5))
    ink_hint: Mapped[str] = mapped_column(Text, default='', server_default='')  # mã mực khách hay lấy, chỉ để điều phối tham khảo
    question: Mapped[str] = mapped_column(Text, default='', server_default='')
    status: Mapped[str] = mapped_column(String(8), default='CHO', server_default='CHO')
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    customer_sure: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))  # 0102: AI đoán khách, điều phối xác nhận
    from_triage: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))   # 0102: Trưởng nhóm AI đọc tin tạo
    drop_reason: Mapped[str] = mapped_column(String(10), default='', server_default='')
    drop_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


CUSTOMER_MESSAGE_KINDS = ('NHAC_NO', 'BAO_GIA', 'HOI_THAM', 'SUA_XONG')


class CustomerMessage(Base):
    """0084 đợt 4: tin soạn sẵn gửi khách (TUẤN duyệt mẫu 06/11/2026). App soạn từ số liệu thật, người làm sửa rồi tự gửi:
    qua bot Zalo công ty (khách đã gắn) hoặc sao chép gửi bằng Zalo cá nhân. Không bao giờ tự gửi."""
    __tablename__ = 'customer_messages'
    __table_args__ = (
        CheckConstraint(_in('kind', CUSTOMER_MESSAGE_KINDS), name='ck_customer_messages_kind'),
        CheckConstraint("status in ('CHO','DA_GUI','DA_BO')", name='ck_customer_messages_status'),
        CheckConstraint("source in ('APP','ZALO')", name='ck_customer_messages_source'),
        CheckConstraint("sent_via in ('','BOT','CA_NHAN')", name='ck_customer_messages_sent_via'),
        CheckConstraint("(status = 'DA_GUI') = (sent_via <> '')", name='ck_customer_messages_sent'),
        Index('ix_customer_messages_status', 'status', 'created_at', 'id'),
        Index('ix_customer_messages_customer', 'customer_code', 'kind', 'decided_at'),
        Index('ix_customer_messages_creator', 'created_by', 'status'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(10))
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'))
    ref_type: Mapped[str] = mapped_column(String(16), default='', server_default='')  # quote / service_ticket
    ref_id: Mapped[int | None] = mapped_column(BigInteger)
    facts: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')  # số liệu đã dùng để soạn
    draft_text: Mapped[str] = mapped_column(Text)  # bản app soạn lúc đầu
    text: Mapped[str] = mapped_column(Text)  # bản hiện tại / bản cuối đã gửi
    source: Mapped[str] = mapped_column(String(6), default='APP', server_default='APP')
    status: Mapped[str] = mapped_column(String(8), default='CHO', server_default='CHO')
    sent_via: Mapped[str] = mapped_column(String(8), default='', server_default='')
    chat_pk: Mapped[int | None] = mapped_column(ForeignKey('zalo_chats.id'))
    zalo_message_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_messages.id'))
    ai_job_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_ai_jobs.id'))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    drop_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    reply_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')


CUSTOMER_INK_CALL_RESULTS = ('DAT_MUC', 'HEN_LAI', 'KHONG_NGHE', 'CON_MUC', 'CHUYEN_NOI_KHAC')


class CustomerInkCall(Base):
    """0080: kết quả gọi hỏi thăm khách lâu chưa lấy mực (TUẤN duyệt 06/11/2026). Chỉ ghi chú, không tiền, không kho."""
    __tablename__ = 'customer_ink_calls'
    __table_args__ = (
        CheckConstraint(_in('result', CUSTOMER_INK_CALL_RESULTS), name='ck_customer_ink_calls_result'),
        Index('ix_customer_ink_calls_customer', 'customer_code', 'called_at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'))
    result: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    called_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    called_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ZNS_KINDS = ('HOI_THAM', 'NHAC_MUC')
ZNS_AUTO_KINDS = ('DON_HANG', 'SUA_XONG', 'HOI_THAM')  # 0129 tin tự gửi theo sự kiện
ZNS_BATCH_STATUSES = ('CHO_DUYET', 'DANG_GUI', 'TAM_DUNG', 'XONG', 'DA_BO')
ZNS_MESSAGE_STATUSES = ('CHO', 'BO', 'DANG', 'DA_GUI', 'LOI')


class ZaloOaConfig(Base):
    """0125 Zalo OA + ZNS (TUẤN 11/12/2026): một dòng (id=1) giữ kết nối OA. Khóa bí mật và token mã hóa (app/zalo_oa.py),
    không bao giờ hiện lại trên trang. Chỉ giám đốc sửa."""
    __tablename__ = 'zalo_oa_config'
    __table_args__ = (CheckConstraint('id = 1', name='ck_zalo_oa_config_single'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    app_id: Mapped[str] = mapped_column(String(40), default='', server_default='')
    secret_enc: Mapped[str] = mapped_column(Text, default='', server_default='')
    access_enc: Mapped[str] = mapped_column(Text, default='', server_default='')
    refresh_enc: Mapped[str] = mapped_column(Text, default='', server_default='')
    access_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refresh_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    oa_id: Mapped[str] = mapped_column(String(40), default='', server_default='')
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    last_error: Mapped[str] = mapped_column(Text, default='', server_default='')
    # Đang xin quyền: state + code_verifier (PKCE) của lượt bấm Kết nối gần nhất.
    oauth_state: Mapped[str] = mapped_column(String(64), default='', server_default='')
    oauth_verifier_enc: Mapped[str] = mapped_column(Text, default='', server_default='')
    verify_code: Mapped[str] = mapped_column(String(120), default='', server_default='')  # xác thực domain với Zalo
    template_hoi_tham: Mapped[str] = mapped_column(String(20), default='', server_default='')
    template_nhac_muc: Mapped[str] = mapped_column(String(20), default='', server_default='')
    # 0129 ZNS tự gửi (TUẤN 16/12/2026): mẫu giao dịch + công tắc từng mẫu. *_since có giá trị = đang bật, chỉ gửi việc từ lúc bật.
    template_don_hang: Mapped[str] = mapped_column(String(20), default='', server_default='')
    template_sua_xong: Mapped[str] = mapped_column(String(20), default='', server_default='')
    auto_don_hang_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_sua_xong_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_hoi_tham_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_daily_max: Mapped[int] = mapped_column(Integer, default=50, server_default='50')
    auto_paused: Mapped[str] = mapped_column(Text, default='', server_default='')  # lý do dừng tự gửi (lỗi token, hết ví…)
    wallet_amount: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')  # tiền ví ZNS anh nạp (VNĐ)
    wallet_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # lúc nạp/ghi số dư
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')


class ZnsBatch(Base):
    """0125: một đợt tin ZNS. Kinh doanh lập danh sách, giám đốc duyệt rồi app mới gửi (tin gửi khách luôn duyệt tay)."""
    __tablename__ = 'zns_batches'
    __table_args__ = (CheckConstraint(_in('kind', ZNS_KINDS), name='ck_zns_batches_kind'),
                      CheckConstraint(_in('status', ZNS_BATCH_STATUSES), name='ck_zns_batches_status'),
                      CheckConstraint("(status in ('CHO_DUYET','DA_BO')) = (approved_at is null)", name='ck_zns_batches_approved'),
                      Index('ix_zns_batches_open', 'kind', unique=True, postgresql_where=text("status in ('CHO_DUYET','DANG_GUI','TAM_DUNG')")))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default='CHO_DUYET', server_default='CHO_DUYET')
    template_id: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')  # lý do tạm dừng / bỏ
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    approved_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    messages: Mapped[list['ZnsMessage']] = relationship(order_by='ZnsMessage.id', back_populates='batch')


class ZnsMessage(Base):
    """0125: một tin ZNS trong đợt. ref = phiếu dịch vụ (hỏi thăm) hoặc khách (nhắc mực); tracking_id duy nhất chống gửi trùng.
    0129: tin tự gửi không có đợt (batch_id trống) và có kind + order_id/ticket_id; mỗi việc một tin mỗi loại."""
    __tablename__ = 'zns_messages'
    __table_args__ = (CheckConstraint(_in('status', ZNS_MESSAGE_STATUSES), name='ck_zns_messages_status'),
                      CheckConstraint('(batch_id is not null) or (kind is not null)', name='ck_zns_messages_batch_or_kind'),
                      CheckConstraint('kind is null or ' + _in('kind', ZNS_AUTO_KINDS), name='ck_zns_messages_kind'),
                      UniqueConstraint('tracking_id', name='uq_zns_messages_tracking'),
                      UniqueConstraint('one_ref', name='uq_zns_messages_one_ref'),
                      Index('ix_zns_messages_customer', 'customer_code', 'created_at'),
                      Index('ix_zns_messages_ticket', 'ticket_id'),
                      Index('uq_zns_auto_order', 'kind', 'order_id', unique=True,
                            postgresql_where=text('batch_id is null and order_id is not null')),
                      Index('uq_zns_auto_ticket', 'kind', 'ticket_id', unique=True,
                            postgresql_where=text('batch_id is null and ticket_id is not null')),
                      Index('ix_zns_auto_queue', 'status', 'id', postgresql_where=text('batch_id is null')))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey('zns_batches.id'), index=True)
    kind: Mapped[str | None] = mapped_column(String(10))
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'))
    phone: Mapped[str] = mapped_column(String(11))
    params: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    status: Mapped[str] = mapped_column(String(8), default='CHO', server_default='CHO')
    tracking_id: Mapped[str] = mapped_column(String(48))
    msg_id: Mapped[str] = mapped_column(String(64), default='', server_default='')
    error: Mapped[str] = mapped_column(Text, default='', server_default='')
    price: Mapped[int] = mapped_column(Integer, default=0, server_default='0')  # 0129 phí Zalo của tin đã gửi (VNĐ)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    one_ref: Mapped[str | None] = mapped_column(String(40))  # 0130 mã lượt hỏi thăm Office AI ONE chọn
    one_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 0130 đã báo ONE kết quả
    batch: Mapped[ZnsBatch | None] = relationship(back_populates='messages')


class ZnsBlock(Base):
    """0125: số điện thoại khách không muốn nhận tin ZNS. Có ở đây thì không bao giờ lên danh sách gửi."""
    __tablename__ = 'zns_blocks'
    phone: Mapped[str] = mapped_column(String(11), primary_key=True)
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductionBom(Base):
    """0081: định mức vật tư cho 1 thành phẩm tốt (TUẤN duyệt 06/11/2026). Chỉ để điền sẵn phiếu SX, không ghi kho."""
    __tablename__ = 'production_boms'
    product_code: Mapped[str] = mapped_column(String(16), ForeignKey('products.code'), primary_key=True)
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    updated_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lines: Mapped[list['ProductionBomLine']] = relationship(order_by='ProductionBomLine.line_no', cascade='all, delete-orphan')


class ProductionBomLine(Base):
    __tablename__ = 'production_bom_lines'
    __table_args__ = (CheckConstraint('qty > 0', name='ck_production_bom_lines_qty'),
                      CheckConstraint('material_code <> product_code', name='ck_production_bom_lines_self'))
    product_code: Mapped[str] = mapped_column(String(16), ForeignKey('production_boms.product_code', ondelete='CASCADE'), primary_key=True)
    material_code: Mapped[str] = mapped_column(String(16), ForeignKey('products.code'), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))


class VirtualAgent(Base):
    """0085 Nhân viên ảo: mỗi dòng một nhân viên ảo (TAT_CA là công tắc tổng). Chỉ giám đốc sửa."""
    __tablename__ = 'virtual_agents'
    __table_args__ = (CheckConstraint("mode in ('TU_LAM','CHAY_THU')", name='ck_virtual_agents_mode'),)
    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    mode: Mapped[str] = mapped_column(String(10), default='TU_LAM', server_default='TU_LAM')
    config: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class VirtualAgentLog(Base):
    """0085 Nhật ký nhân viên ảo: việc đã làm (giao, nhắc, báo, bỏ qua, chạy thử, hoàn tác, đổi cài đặt) kèm lý do."""
    __tablename__ = 'virtual_agent_log'
    __table_args__ = (Index('ix_virtual_agent_log_at', 'at', 'id'), Index('ix_virtual_agent_log_ticket', 'ticket_id', 'agent', 'action'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    agent: Mapped[str] = mapped_column(String(12))
    action: Mapped[str] = mapped_column(String(12))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    target_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    undone_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_virtual_agent_log_actor'))  # 0140: ai ra lệnh qua Zalo


class TeamTask(Base):
    """0101 Đội AI: mỗi việc đang mở trong Việc của tôi một dòng, Trưởng nhóm AI gắn người phụ trách và hạn.
    Chỉ là bảng theo dõi, không thay quyền hay trạng thái chứng từ. done_at = việc đã biến khỏi Việc của tôi."""
    __tablename__ = 'team_tasks'
    __table_args__ = (Index('ux_team_tasks_open', 'item_key', 'ref', unique=True, postgresql_where=text('done_at IS NULL')),
                      Index('ix_team_tasks_owner', 'owner_id', 'done_at'), Index('ix_team_tasks_seen', 'first_seen_at'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    item_key: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str] = mapped_column(String(80))
    number: Mapped[str] = mapped_column(String(80), default='', server_default='')
    title: Mapped[str] = mapped_column(Text, default='', server_default='')
    link: Mapped[str] = mapped_column(Text, default='', server_default='')
    owner_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    director_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_override: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))   # 0103: giám đốc nhắn dời hạn
    note: Mapped[str] = mapped_column(Text, default='', server_default='')


class ZaloTriage(Base):
    """0102 Trưởng nhóm AI đọc tin Zalo: mỗi tin khách một dòng, Z2 chia loại, app giao người (TUẤN duyệt 15/11/2026)."""
    __tablename__ = 'zalo_triage'
    __table_args__ = (CheckConstraint("status in ('CHO_AI','XONG','BO_QUA','LOI')", name='ck_zalo_triage_status'),
                      CheckConstraint("intent in ('','SUA','MUC','HOI_GIA','CONG_NO','KHAC')", name='ck_zalo_triage_intent'),
                      Index('ix_zalo_triage_open', 'owner_id', 'done_at'), Index('ix_zalo_triage_status', 'status', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey('zalo_messages.id'), unique=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_ai_jobs.id'))
    status: Mapped[str] = mapped_column(String(8), default='CHO_AI', server_default='CHO_AI')
    intent: Mapped[str] = mapped_column(String(8), default='', server_default='')
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))
    customer_sure: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    summary: Mapped[str] = mapped_column(Text, default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    draft_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_ticket_drafts.id'))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ZaloReplyDraft(Base):
    """0109 AI soạn sẵn câu trả lời trong Tất cả tin Zalo (TUẤN duyệt mẫu 19/11/2026). AI không tự gửi."""
    __tablename__ = 'zalo_reply_drafts'
    __table_args__ = (CheckConstraint("status in ('DANG','XONG','LOI','DA_GUI','BO')", name='ck_zalo_reply_drafts_status'),
                      Index('ix_zalo_reply_drafts_chat', 'chat_pk', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_pk: Mapped[int] = mapped_column(ForeignKey('zalo_chats.id'))
    job_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_ai_jobs.id'))
    status: Mapped[str] = mapped_column(String(8), default='DANG', server_default='DANG')
    facts: Mapped[str] = mapped_column(Text, default='', server_default='')  # số liệu app đưa cho AI (để soát số lạ)
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))  # trống = Trả lời tự động soạn
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_message_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_messages.id'))


class ApprovalLimit(Base):
    """0091 Hạn mức duyệt: giám đốc giao kế toán duyệt thay trong hạn mức (TUẤN duyệt 11/11/2026). 0 = không giao."""
    __tablename__ = 'approval_limits'
    __table_args__ = (CheckConstraint("key in ('BO_SUNG','NGHI','TAM_UNG','HUY_HANG','CHI_PHI','TU_XAC_NHAN')", name='ck_approval_limits_key'),
                      CheckConstraint('value >= 0', name='ck_approval_limits_value'),
                      CheckConstraint('(pending_value is null) = (pending_from is null) and (pending_value is null or pending_value >= 0)',
                                      name='ck_approval_limits_pending'))
    key: Mapped[str] = mapped_column(String(16), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0124 Sổ quy tắc (TUẤN duyệt 09/12/2026): mức mới chờ tới ngày áp dụng (mặc định ngày 1 tháng sau).
    pending_value: Mapped[int | None] = mapped_column(BigInteger)
    pending_from: Mapped[date | None] = mapped_column(Date)
    pending_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', name='fk_approval_limits_pending_by'))


class RepairGroup(Base):
    """0092 Nhóm máy sửa (Laser A4 đơn năng…): giá gói sửa đặt theo nhóm, model khác nhóm thì ghi đè."""
    __tablename__ = 'repair_groups'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true')


class RepairModel(Base):
    """0092 Model máy thuộc một nhóm máy; dùng để tra giá gói và giá riêng theo model."""
    __tablename__ = 'repair_models'
    __table_args__ = (Index('uq_repair_models_name', text('lower(name)'), unique=True),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    group_id: Mapped[int] = mapped_column(ForeignKey('repair_groups.id'))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true')
    search_text: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PriceService(Base):
    """0092 Dịch vụ trong Bảng giá chung: GOI = gói sửa 3 cấp (giá ở repair_prices), PHI = dịch vụ/phụ phí một giá.

    Giá chưa VAT. customer_name là tên in cho khách, {model} được thay bằng tên model máy.
    technical_note và phương án (repair_options) chỉ nội bộ, không ra tài liệu gửi khách.
    """
    __tablename__ = 'price_services'
    __table_args__ = (CheckConstraint("kind in ('GOI','PHI')", name='ck_price_services_kind'),
                      CheckConstraint('price >= 0', name='ck_price_services_price'),
                      CheckConstraint('warranty_months between 0 and 60', name='ck_price_services_warranty'),
                      Index('uq_price_services_name', 'kind', text('lower(name)'), unique=True))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(4))
    name: Mapped[str] = mapped_column(String(160))
    customer_name: Mapped[str] = mapped_column(String(200), default='', server_default='')
    description: Mapped[str] = mapped_column(Text, default='', server_default='')
    technical_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    unit: Mapped[str] = mapped_column(String(32), default='lần', server_default='lần')
    price: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    warranty_months: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    scope_1: Mapped[str] = mapped_column(Text, default='', server_default='')
    scope_2: Mapped[str] = mapped_column(Text, default='', server_default='')
    scope_3: Mapped[str] = mapped_column(Text, default='', server_default='')
    hours_1: Mapped[Decimal] = mapped_column(Numeric(4, 1), default=Decimal(0), server_default='0')
    hours_2: Mapped[Decimal] = mapped_column(Numeric(4, 1), default=Decimal(0), server_default='0')
    hours_3: Mapped[Decimal] = mapped_column(Numeric(4, 1), default=Decimal(0), server_default='0')
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true')
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    # 0099 (PHI): phụ phí hay dịch vụ; dịch vụ giá theo nhóm máy/model (repair_prices cấp 1) hay một giá.
    is_fee: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    by_model: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    search_text: Mapped[str] = mapped_column(Text, default='', server_default='')
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __mapper_args__ = {'version_id_col': version}


class RepairPrice(Base):
    """0092 Giá gói của dịch vụ GOI cho một nhóm máy, hoặc giá riêng cho một model.

    0137 (TUẤN duyệt 23/12/2026): bỏ 3 cấp, level là LOẠI GIÁ: 1 = Tại cửa hàng (khách mang máy tới),
    2 = Tận nơi (gồm công thợ, nhận/trả máy, bảo hành tận nơi). Dịch vụ PHI theo model chỉ dùng level 1."""
    __tablename__ = 'repair_prices'
    __table_args__ = (CheckConstraint('level between 1 and 2', name='ck_repair_prices_level'),
                      CheckConstraint('price > 0', name='ck_repair_prices_price'),
                      CheckConstraint('price_genuine is null or price_genuine > 0', name='ck_repair_prices_genuine'),
                      CheckConstraint('warranty_months between 0 and 60', name='ck_repair_prices_warranty'),
                      CheckConstraint('(group_id is null) <> (model_id is null)', name='ck_repair_prices_target'),
                      Index('uq_repair_prices_group', 'service_id', 'group_id', 'level', unique=True, postgresql_where=text('group_id is not null')),
                      Index('uq_repair_prices_model', 'service_id', 'model_id', 'level', unique=True, postgresql_where=text('model_id is not null')))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey('price_services.id', ondelete='CASCADE'), index=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey('repair_groups.id'))
    model_id: Mapped[int | None] = mapped_column(ForeignKey('repair_models.id', ondelete='CASCADE'))
    level: Mapped[int] = mapped_column(Integer)
    price: Mapped[int] = mapped_column(BigInteger)
    price_genuine: Mapped[int | None] = mapped_column(BigInteger)
    warranty_months: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Repair3CapArchive(Base):
    """0137 Bản cất giá gói 3 cấp cũ (repair_prices + phạm vi/giờ chuẩn của gói) trước khi đổi sang 2 loại giá.
    Chỉ để đối chiếu và để downgrade trả lại; app không đọc. kind: PRICE | SERVICE | SPLIT (gói "Thay …" tách ra)."""
    __tablename__ = 'repair_3cap_archive'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    data: Mapped[dict] = mapped_column(JSONB)
    archived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RepairOption(Base):
    """0092 Phương án kỹ thuật của một dịch vụ gói (nội bộ). Từ 0137 chỉ để ghi việc kỹ thuật, không quyết định giá."""
    __tablename__ = 'repair_options'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey('price_services.id', ondelete='CASCADE'), index=True)
    name: Mapped[str] = mapped_column(String(160))
    part_hint: Mapped[str] = mapped_column(String(200), default='', server_default='')
    is_main: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default='0')


class RepairSymptom(Base):
    """0092 Hiện tượng khách tả → dịch vụ gói và khoảng cấp có thể cần (dùng cho Báo giá nhanh). group_id trống = mọi nhóm."""
    __tablename__ = 'repair_symptoms'
    __table_args__ = (CheckConstraint('level_min between 1 and 3 and level_max between level_min and 3', name='ck_repair_symptoms_levels'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    service_id: Mapped[int] = mapped_column(ForeignKey('price_services.id', ondelete='CASCADE'))
    group_id: Mapped[int | None] = mapped_column(ForeignKey('repair_groups.id'))
    level_min: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    level_max: Mapped[int] = mapped_column(Integer, default=3, server_default='3')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true')
    search_text: Mapped[str] = mapped_column(Text, default='', server_default='')


QUICK_QUOTE_STATUSES = ('MOI', 'DA_GUI', 'CHUYEN_PHIEU', 'KHONG_SUA')


class QuickQuote(Base):
    """0093 Báo giá nhanh HG (đợt 2 báo giá sửa chữa): khách hỏi giá khi chưa gửi máy. lines = ảnh chụp giá lúc báo
    [{service_id, name, levels:[..], low, high, ok, reason}], giá gồm VAT. Không trừ kho, không tạo nợ."""
    __tablename__ = 'quick_quotes'
    __table_args__ = (
        CheckConstraint(_in('status', QUICK_QUOTE_STATUSES), name='ck_quick_quotes_status'),
        CheckConstraint("place in ('CUA_HANG','TAN_NOI')", name='ck_quick_quotes_place'),
        CheckConstraint("sent_via in ('','BOT','CA_NHAN')", name='ck_quick_quotes_sent_via'),
        CheckConstraint("price_mode in ('KHOANG','CAP')", name='ck_quick_quotes_price_mode'),
        CheckConstraint('edits >= 0', name='ck_quick_quotes_edits'),
        Index('ix_quick_quotes_status', 'status', 'created_at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True)
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))
    contact: Mapped[str] = mapped_column(String(200), default='', server_default='')
    model_name: Mapped[str] = mapped_column(String(160))
    model_id: Mapped[int | None] = mapped_column(ForeignKey('repair_models.id', ondelete='SET NULL'))
    place: Mapped[str] = mapped_column(String(8), default='CUA_HANG', server_default='CUA_HANG')
    symptoms: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    lines: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    status: Mapped[str] = mapped_column(String(12), default='MOI', server_default='MOI')
    sent_via: Mapped[str] = mapped_column(String(8), default='', server_default='')
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id', ondelete='SET NULL'))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0098 Hỏi giá sửa bản 2: cách ghi giá trong tin, link khách, sửa phiếu giữ số.
    price_mode: Mapped[str] = mapped_column(String(8), default='KHOANG', server_default='KHOANG')
    token: Mapped[str | None] = mapped_column(String(40), unique=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    edits: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    # 0134 Hỏi giá sửa bản 3 đợt 1: ghi chú in trên báo giá; lựa chọn sửa dòng (tên in, mô tả, BH, thứ tự, bỏ dòng, phí).
    print_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    line_edits: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    # 0135 bản 3 đợt 2: nhiều máy một báo giá (mỗi máy model/hiện tượng/số lượng/sửa dòng; lines gắn "may") + mẫu in đã chụp.
    machines: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')
    template: Mapped[dict] = mapped_column(JSONB, default=dict, server_default='{}')
    # 0138: thuế suất lúc lập/sửa phiếu (TUẤN 23/12/2026). Phiếu lưu giá gồm VAT nên tách chưa VAT/thuế theo đúng số này,
    # đổi Thuế VAT mặc định không làm phiếu đã gửi hiện khác đi. Phiếu cũ = 8.
    vat_rate: Mapped[int] = mapped_column(Integer, default=8, server_default='8')


class RepairInspection(Base):
    """0095 Thợ kiểm tra máy (đợt 3 báo giá sửa chữa): một bản cho mỗi phiếu sửa ở xưởng."""
    __tablename__ = 'repair_inspections'
    __table_args__ = (
        CheckConstraint('custom_warranty is null or custom_warranty in (0,1,2,3,6,12)', name='ck_repair_inspections_custom_warranty'),
    )
    ticket_id: Mapped[int] = mapped_column(ForeignKey('service_tickets.id', ondelete='CASCADE'), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(160), default='', server_default='')
    model_id: Mapped[int | None] = mapped_column(ForeignKey('repair_models.id', ondelete='SET NULL'))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    inspected_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    applied_lines: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')  # mô tả dòng PHI đã ghi vào phiếu
    warranty_months: Mapped[int | None] = mapped_column(Integer)
    ai_job_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_ai_jobs.id', ondelete='SET NULL'))  # Codex Z2 soạn mô tả cho khách
    recheck_reason: Mapped[str] = mapped_column(Text, default='', server_default='')  # 0096: khách chưa đồng ý, báo lại kỹ thuật
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    # 0113 Bảo hành riêng phiếu (GĐ/kinh doanh chọn khi Duyệt giá); trống = theo gói trong bảng giá.
    custom_warranty: Mapped[int | None] = mapped_column(Integer)
    __mapper_args__ = {'version_id_col': version}
    items: Mapped[list["RepairInspectionItem"]] = relationship(order_by='RepairInspectionItem.sort', cascade='all, delete-orphan')


class RepairInspectionItem(Base):
    """0095 Một dịch vụ gói thợ chọn khi kiểm tra: phương án, cấp tự tính, cấp chọn (khác thì có lý do), linh kiện dự kiến.
    Từ 0137: level/level_auto là loại giá (1 Tại cửa hàng, 2 Tận nơi; 3 chỉ còn ở phiếu cũ). level_auto theo luồng phiếu,
    level khác level_auto khi kinh doanh/GĐ đổi loại lúc Duyệt giá (level_reason ghi lý do)."""
    __tablename__ = 'repair_inspection_items'
    __table_args__ = (
        CheckConstraint('level between 1 and 3 and level_auto between 1 and 3', name='ck_repair_inspection_items_level'),
        CheckConstraint("level = level_auto or btrim(level_reason) <> ''", name='ck_repair_inspection_items_reason'),
        CheckConstraint("custom_price is null or (custom_price > 0 and btrim(custom_reason) <> '')", name='ck_repair_inspection_items_custom'),
        CheckConstraint('custom_gross is null or (custom_price is not null and custom_gross >= custom_price and custom_gross <= custom_price * 1.1 + 1)', name='ck_repair_inspection_items_custom_gross'),
        UniqueConstraint('ticket_id', 'service_id', name='uq_repair_inspection_items_service'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey('repair_inspections.ticket_id', ondelete='CASCADE'), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey('price_services.id'))
    options: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')
    level_auto: Mapped[int] = mapped_column(Integer)
    level: Mapped[int] = mapped_column(Integer)
    level_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    parts: Mapped[list] = mapped_column(JSONB, default=list, server_default='[]')  # [{code, qty}]
    genuine: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    customer_note: Mapped[str] = mapped_column(Text, default='', server_default='')  # mô tả kết quả cho khách (đã duyệt)
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    # 0112 Giá riêng phiếu (GĐ/kinh doanh chốt khi Duyệt giá, chưa VAT); trống = giá bảng.
    custom_price: Mapped[int | None] = mapped_column(BigInteger)
    custom_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    # 0113 Giá chốt gõ gồm VAT (TUẤN 27/11/2026): giữ đúng số khách trả (790.000 không ra 789.999).
    custom_gross: Mapped[int | None] = mapped_column(BigInteger)


QUOTE_VERSION_STATUSES = ('CHO', 'DONG_Y', 'CHUA_DONG_Y', 'KHONG_SUA', 'THAY_THE', 'THU_HOI')


class RepairQuoteVersion(Base):
    """0096 Một lần gửi báo giá sửa chữa cho khách (lần 1, 2…): bản chụp phần cho khách, link mã ngẫu nhiên, khách trả lời."""
    __tablename__ = 'repair_quote_versions'
    __table_args__ = (
        CheckConstraint("status in ('CHO','DONG_Y','CHUA_DONG_Y','KHONG_SUA','THAY_THE','THU_HOI')", name='ck_repair_quote_versions_status'),
        CheckConstraint("reply_choice in ('','PA1','PA2')", name='ck_repair_quote_versions_choice'),
        CheckConstraint('wanted_price is null or wanted_price >= 0', name='ck_repair_quote_versions_wanted'),
        UniqueConstraint('ticket_id', 'no', name='uq_repair_quote_versions_no'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey('service_tickets.id', ondelete='CASCADE'), index=True)
    no: Mapped[int] = mapped_column(Integer)
    token: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(12), default='CHO', server_default='CHO')
    snapshot: Mapped[dict] = mapped_column(JSONB)
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    ai_job_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_ai_jobs.id', ondelete='SET NULL'))
    valid_until: Mapped[date] = mapped_column(Date)
    sent_via: Mapped[str] = mapped_column(String(8), default='', server_default='')
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    opened_count: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reply_choice: Mapped[str] = mapped_column(String(4), default='', server_default='')
    reply_via: Mapped[str] = mapped_column(String(12), default='', server_default='')
    reply_person: Mapped[str] = mapped_column(String(200), default='', server_default='')
    reply_reason: Mapped[str] = mapped_column(String(200), default='', server_default='')
    reply_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    wanted_price: Mapped[int | None] = mapped_column(BigInteger)
    replied_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    group_id: Mapped[int | None] = mapped_column(ForeignKey('repair_quote_groups.id', ondelete='SET NULL'), index=True)


class RepairQuoteGroup(Base):
    """0100 Báo giá gộp nhiều máy một khách (BGG-yy-nnnnn, mẫu duyệt 15/11/2026): một link /bgg, một tin Zalo, một A4.
    Mỗi máy vẫn là một lần báo giá của phiếu đó (repair_quote_versions.group_id); tiền vẫn ở từng phiếu."""
    __tablename__ = 'repair_quote_groups'
    __table_args__ = (
        CheckConstraint("status in ('CHO','XONG','THU_HOI')", name='ck_repair_quote_groups_status'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'), index=True)
    token: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(8), default='CHO', server_default='CHO')
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    valid_until: Mapped[date] = mapped_column(Date)
    sent_via: Mapped[str] = mapped_column(String(8), default='', server_default='')
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    opened_count: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContractQuote(Base):
    """0097 Báo giá hợp đồng sửa chữa (HD-yy-nnnnn): một khách, nhiều model, gói × cấp đã chọn; ký rồi thành giá hợp đồng."""
    __tablename__ = 'contract_quotes'
    __table_args__ = (
        CheckConstraint("status in ('CHO','DA_KY','NGUNG')", name='ck_contract_quotes_status'),
        CheckConstraint('discount_pct between 0 and 50', name='ck_contract_quotes_discount'),
        CheckConstraint('apply_months between 1 and 36', name='ck_contract_quotes_months'),
        CheckConstraint("status <> 'DA_KY' or (signed_on is not null and apply_until is not null)", name='ck_contract_quotes_signed'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'), index=True)
    contact_name: Mapped[str] = mapped_column(String(200), default='', server_default='')
    contact_phone: Mapped[str] = mapped_column(String(40), default='', server_default='')
    status: Mapped[str] = mapped_column(String(8), default='CHO', server_default='CHO')
    levels: Mapped[list] = mapped_column(JSONB)
    discount_pct: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    valid_until: Mapped[date] = mapped_column(Date)
    apply_months: Mapped[int] = mapped_column(Integer, default=12, server_default='12')
    free_check: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true')
    payment_terms: Mapped[str] = mapped_column(Text, default='', server_default='')
    snapshot: Mapped[dict] = mapped_column(JSONB)
    token: Mapped[str] = mapped_column(String(40), unique=True)
    text: Mapped[str] = mapped_column(Text, default='', server_default='')
    sent_via: Mapped[str] = mapped_column(String(8), default='', server_default='')
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    opened_count: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signed_on: Mapped[date | None] = mapped_column(Date)
    apply_until: Mapped[date | None] = mapped_column(Date)
    signed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    signed_note: Mapped[str] = mapped_column(Text, default='', server_default='')
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    stop_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')

    __mapper_args__ = {'version_id_col': version}


class OneTombstone(Base):
    """Cổng ONE (0126): bản ghi đã xóa cứng, khách gộp, khách/hàng chuyển chạy thử. Chỉ trigger database ghi vào."""
    __tablename__ = 'one_tombstones'
    __table_args__ = (CheckConstraint("reason in ('deleted','merged','hidden')", name='ck_one_tombstones_reason'),
                      Index('ix_one_tombstones_deleted_at', 'deleted_at', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    entity: Mapped[str] = mapped_column(String(24))
    external_id: Mapped[str] = mapped_column(String(80))
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str] = mapped_column(String(16))
    merged_into: Mapped[str | None] = mapped_column(String(16))


class OneRateHit(Base):
    """Cổng ONE (0126): đếm yêu cầu theo khóa trong từng phút (M) / ngày (D), dùng chung cho mọi worker."""
    __tablename__ = 'one_rate_hits'
    key_id: Mapped[int] = mapped_column(ForeignKey('ai_keys.id', ondelete='CASCADE'), primary_key=True)
    win: Mapped[str] = mapped_column(String(1), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, default=0)


class OneOutbox(Base):
    """0127 (TUẤN 13/12/2026): tin anh duyệt trong ONE, app gửi qua Zalo Bot công ty (app/one_outbox.py).
    Mỗi id ONE chỉ gửi một lần: ghi dòng trước khi gửi; ONE hỏi lại thì chỉ báo lại kết quả cũ."""
    __tablename__ = 'one_outbox'
    __table_args__ = (CheckConstraint("result in ('','sent','no_chat','failed')", name='ck_one_outbox_result'),
                      Index('ix_one_outbox_unreported', 'reported_at', 'created_at'))
    one_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_code: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(40), default='', server_default='')
    chat_pk: Mapped[int | None] = mapped_column(ForeignKey('zalo_chats.id'))
    zalo_message_id: Mapped[int | None] = mapped_column(ForeignKey('zalo_messages.id'))
    result: Mapped[str] = mapped_column(String(8), default='', server_default='')
    error: Mapped[str] = mapped_column(String(300), default='', server_default='')
    # 0147: mã lý do app bỏ tin ONE giao (app_sent | app_off | over_cap), báo về ONE. Trống = không phải app bỏ.
    reason: Mapped[str] = mapped_column(String(16), default='', server_default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OneLane(Base):
    """0147 (TUẤN 29/12/2026): cài đặt làn "Việc ONE giao" trong app, một dòng (id=1). Công tắc nhận theo loại việc và trần tin
    mỗi ngày, tách khỏi phần app tự làm. Chỉ giám đốc sửa (app/viec_one_giao.py)."""
    __tablename__ = 'one_lane'
    __table_args__ = (CheckConstraint('id = 1', name='ck_one_lane_single'),
                      CheckConstraint('daily_max between 0 and 500', name='ck_one_lane_daily_max'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    take_debt: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    take_repurchase: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    take_other: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    take_targets: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    daily_max: Mapped[int] = mapped_column(Integer, default=20, server_default='20')
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')


class WebFormConfig(Base):
    """0149 (TUẤN 30/12/2026): app tự đọc yêu cầu báo giá, đơn đặt trên website, một dòng (id=1). Khóa cổng web lưu mã hóa.
    Chỉ giám đốc sửa (app/khach_web.py)."""
    __tablename__ = 'web_form_config'
    __table_args__ = (CheckConstraint('id = 1', name='ck_web_form_config_single'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    feed_url: Mapped[str] = mapped_column(String(300), default='', server_default='')
    key_enc: Mapped[str] = mapped_column(Text, default='', server_default='')
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # khách gửi trước giờ này không giao việc
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str] = mapped_column(String(20), default='', server_default='')  # mã trong khach_web.ERRORS
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')


WEB_REQUEST_RESULTS = ('', 'DA_TRA_LOI', 'BO', 'TRUOC_NOI')


class WebRequest(Base):
    """0149: khách gửi yêu cầu báo giá hoặc đặt hàng trên website, giao một nhân viên bán hàng trả lời (app/khach_web.py)."""
    __tablename__ = 'web_requests'
    __table_args__ = (CheckConstraint("kind in ('quote','order')", name='ck_web_requests_kind'),
                      CheckConstraint(_in('result', WEB_REQUEST_RESULTS), name='ck_web_requests_result'),
                      CheckConstraint("(result = '') = (done_at is null)", name='ck_web_requests_done'),
                      Index('ix_web_requests_open', 'owner_id', 'done_at'), Index('ix_web_requests_received', 'received_at', 'id'))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ext_id: Mapped[str] = mapped_column(String(60), unique=True)  # mã của web: q-<số> báo giá, o-<số> đơn
    kind: Mapped[str] = mapped_column(String(8))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    name: Mapped[str] = mapped_column(String(200), default='', server_default='')
    phone: Mapped[str] = mapped_column(String(20), default='', server_default='')
    tax_code: Mapped[str] = mapped_column(String(20), default='', server_default='')
    product: Mapped[str] = mapped_column(String(200), default='', server_default='')
    quantity: Mapped[int | None] = mapped_column(Integer)
    area: Mapped[str] = mapped_column(String(100), default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    campaign_code: Mapped[str] = mapped_column(String(40), default='', server_default='')
    utm_source: Mapped[str] = mapped_column(String(30), default='', server_default='')
    page: Mapped[str] = mapped_column(String(300), default='', server_default='')
    order_number: Mapped[str] = mapped_column(String(40), default='', server_default='')
    order_total: Mapped[int | None] = mapped_column(BigInteger)
    customer_code: Mapped[str | None] = mapped_column(ForeignKey('customers.code'))  # khách cũ có đúng SĐT này
    owner_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(String(12), default='', server_default='')
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    one_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # đã báo ONE giờ trả lời
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')


# 0126 cổng ONE: đọc tăng dần theo (updated_at, khóa).
Index('ix_suppliers_updated_at', Supplier.updated_at, Supplier.code)
Index('ix_purchase_orders_updated_at', PurchaseOrder.updated_at, PurchaseOrder.id)
Index('ix_supplier_payments_updated_at', SupplierPayment.updated_at, SupplierPayment.id)
Index('ix_cash_docs_updated_at', CashDoc.updated_at, CashDoc.id)
Index('ix_service_expenses_updated_at', ServiceExpense.updated_at, ServiceExpense.id)
Index('ix_day_closings_updated_at', DayClosing.updated_at, DayClosing.day)


class InvoiceRequest(Base):
    """0132 Nhắc xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026): thợ tích "Khách cần xuất hóa đơn" khi hoàn thành phiếu
    (đợt 2: đơn bán). Kế toán đánh dấu Đã xuất (số + ngày) hoặc Không xuất (lý do). Không đụng tiền, công nợ, kho."""
    __tablename__ = 'invoice_requests'
    __table_args__ = (
        CheckConstraint("status in ('CHO_XUAT','DA_XUAT','KHONG_XUAT')", name='ck_invoice_requests_status'),
        CheckConstraint('num_nonnulls(ticket_id, order_id) = 1', name='ck_invoice_requests_source'),
        CheckConstraint("status <> 'DA_XUAT' or (invoice_number <> '' and invoice_date is not null)", name='ck_invoice_requests_done'),
        CheckConstraint("status <> 'KHONG_XUAT' or reason <> ''", name='ck_invoice_requests_skip'),
        Index('uq_invoice_requests_ticket', 'ticket_id', unique=True, postgresql_where=text('ticket_id is not null')),
        Index('uq_invoice_requests_order', 'order_id', unique=True, postgresql_where=text('order_id is not null')),
        Index('ix_invoice_requests_status', 'status', 'requested_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey('service_tickets.id'))
    order_id: Mapped[int | None] = mapped_column(ForeignKey('sales_orders.id'))
    customer_code: Mapped[str] = mapped_column(ForeignKey('customers.code'))
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    status: Mapped[str] = mapped_column(String(12), default='CHO_XUAT', server_default='CHO_XUAT')
    invoice_number: Mapped[str] = mapped_column(String(32), default='', server_default='')
    invoice_date: Mapped[date | None] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    requested_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class CompanyDocFolder(Base):
    """0144 Tủ hồ sơ công ty (TUẤN duyệt thiết kế 29/12/2026): 9 tủ gốc 01–09 khớp thư mục HỒ SƠ CÔNG TY.
    Quyền theo tủ nằm ở app/company_docs.py (FOLDER_RULES); default_access chỉ để hiển thị mức mặc định."""
    __tablename__ = 'company_doc_folders'
    __table_args__ = (
        CheckConstraint("default_access in ('gd_only','gd_kt','all_staff')", name='ck_company_doc_folders_access'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey('company_doc_folders.id'))
    default_access: Mapped[str] = mapped_column(String(12), default='gd_kt', server_default='gd_kt')
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))


class CompanyDocument(Base):
    """Một hồ sơ trong tủ (giấy phép, hợp đồng, tờ khai...). Không xóa: chỉ chuyển Lưu trữ kèm lý do.
    "Hết hạn" tính từ expiry_date so với hôm nay, không lưu thành trạng thái."""
    __tablename__ = 'company_documents'
    __table_args__ = (
        CheckConstraint("status in ('DANG_DUNG','LUU_TRU')", name='ck_company_documents_status'),
        CheckConstraint("access_override in ('inherit','gd_only','gd_kt','all_staff')", name='ck_company_documents_access'),
        CheckConstraint('remind_before_days between 0 and 365', name='ck_company_documents_remind'),
        CheckConstraint("status <> 'LUU_TRU' or (archived_at is not null and archive_reason <> '')", name='ck_company_documents_archived'),
        Index('ix_company_documents_folder', 'folder_id', 'status'),
        Index('ix_company_documents_expiry', 'expiry_date'),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    folder_id: Mapped[int] = mapped_column(ForeignKey('company_doc_folders.id'))
    doc_code: Mapped[str] = mapped_column(String(64), default='', server_default='')
    title: Mapped[str] = mapped_column(String(255))
    partner_name: Mapped[str] = mapped_column(String(255), default='', server_default='')
    issued_date: Mapped[date | None] = mapped_column(Date)
    expiry_date: Mapped[date | None] = mapped_column(Date)
    remind_before_days: Mapped[int] = mapped_column(Integer, default=30, server_default='30')
    access_override: Mapped[str] = mapped_column(String(12), default='inherit', server_default='inherit')
    tags: Mapped[str] = mapped_column(Text, default='', server_default='')
    note: Mapped[str] = mapped_column(Text, default='', server_default='')
    search_text: Mapped[str] = mapped_column(Text, default='', server_default='')
    status: Mapped[str] = mapped_column(String(12), default='DANG_DUNG', server_default='DANG_DUNG')
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text('false'))
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    archive_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    __mapper_args__ = {'version_id_col': version}


class CompanyDocumentFile(Base):
    """Tệp của một hồ sơ. Tệp nằm ở files_dir/ho-so-cong-ty/ (tên UUID), bảng chỉ giữ đường dẫn.
    Không sửa, không xóa: tải bản mới thì bản cũ is_current=false, vẫn xem lại được."""
    __tablename__ = 'company_document_files'
    __table_args__ = (
        CheckConstraint("file_role in ('preview_pdf','source_doc','attachment')", name='ck_company_document_files_role'),
        CheckConstraint('size_bytes > 0', name='ck_company_document_files_size'),
        CheckConstraint('file_version >= 1', name='ck_company_document_files_version'),
        Index('ix_company_document_files_doc', 'document_id', 'file_role', 'is_current'),
        # Mỗi hồ sơ chỉ một bản PDF xem và một bản gốc đang dùng; tệp kèm thì nhiều.
        Index('uq_company_document_files_current', 'document_id', 'file_role', unique=True,
              postgresql_where=text("is_current and file_role <> 'attachment'")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey('company_documents.id'))
    file_role: Mapped[str] = mapped_column(String(16))
    file_version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    original_name: Mapped[str] = mapped_column(String(255))
    storage_rel_path: Mapped[str] = mapped_column(String(255), unique=True)
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text('true'))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
