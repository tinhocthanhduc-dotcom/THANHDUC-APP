from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from .vat import current as _vat_now


class ProductionLineIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    product_code: str = Field(min_length=1, max_length=16)
    qty_plan: Decimal = Field(default=0, ge=0, max_digits=14, decimal_places=3)
    note: str = Field(default='', max_length=2000)


class ProductionOutputIn(BaseModel):
    """SX2: một thành phẩm trên phiếu, mỗi mã một dòng."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    product_code: str = Field(min_length=1, max_length=16)
    qty_plan: int = Field(gt=0, le=2147483647)


class ProductionIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    kind: Literal['DO_MUC', 'TAN_TRANG', 'LAP_RAP']
    # Một thành phẩm: product_code + qty_plan như SX1. Nhiều thành phẩm: outputs; khi đó hai ô kia để trống.
    product_code: str | None = Field(default=None, min_length=1, max_length=16)
    qty_plan: int | None = Field(default=None, gt=0, le=2147483647)
    outputs: list[ProductionOutputIn] = Field(default_factory=list, max_length=50)
    technician_id: int | None = None
    from_warehouse_code: str | None = None
    to_warehouse_code: str = Field(min_length=1, max_length=16)
    note: str = Field(default='', max_length=2000)
    lines: list[ProductionLineIn] = Field(default_factory=list, max_length=200)

    @model_validator(mode='after')
    def _outputs(self):
        if not self.outputs:
            if not self.product_code or not self.qty_plan:
                raise ValueError('Chọn ít nhất một thành phẩm và số định làm.')
            self.outputs = [ProductionOutputIn(product_code=self.product_code, qty_plan=self.qty_plan)]
        elif self.product_code or self.qty_plan:
            raise ValueError('Nhiều thành phẩm thì chỉ gửi outputs.')
        if len({o.product_code for o in self.outputs}) != len(self.outputs):
            raise ValueError('Mỗi thành phẩm chỉ một dòng.')
        return self


class ProductionVersion(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(gt=0)


class ProductionAssign(ProductionVersion):
    technician_id: int


class ProductionUsed(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    line_no: int | None = Field(default=None, gt=0)
    product_code: str | None = None
    qty_used: Decimal = Field(ge=0, max_digits=14, decimal_places=3)


class ProductionOutputDone(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    line_no: int | None = Field(default=None, gt=0)
    product_code: str | None = None
    qty_good: int = Field(ge=0, le=2147483647)
    qty_scrap: int = Field(default=0, ge=0, le=2147483647)


class ProductionMaterials(ProductionVersion):
    """Bổ sung vật tư cho phiếu đã hoàn thành không vật tư (trước khi nhận kho)."""
    lines: list[ProductionUsed] = Field(default_factory=list, max_length=200)
    # B2 (09/12/2026): vật tư thợ lấy ở cửa hàng chưa chuyển về kho thợ thì xuất thẳng từ kho nội bộ đó.
    from_warehouse_code: str | None = Field(default=None, max_length=32)


class ProductionComplete(ProductionMaterials):
    # Một thành phẩm: qty_good/qty_scrap như SX1. Nhiều thành phẩm: outputs theo từng mã.
    qty_good: int | None = Field(default=None, ge=0, le=2147483647)
    qty_scrap: int | None = Field(default=None, ge=0, le=2147483647)
    outputs: list[ProductionOutputDone] = Field(default_factory=list, max_length=50)
    void_reason: str = Field(default='', max_length=2000)
    # Không có dòng vật tư nào: phải xác nhận kèm lý do, giá vốn vật tư = 0.
    confirm_no_material: bool = False
    no_material_reason: str = Field(default='', max_length=2000)


class ProductionOutputReceive(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    line_no: int | None = Field(default=None, gt=0)
    product_code: str | None = None
    qty_received: int = Field(ge=0, le=2147483647)
    serials: list[str] = Field(default_factory=list, max_length=1000)


class ProductionReceive(ProductionVersion):
    qty_received: int | None = Field(default=None, gt=0, le=2147483647)
    note: str = Field(default="", max_length=2000)
    serials: list[str] = Field(default_factory=list, max_length=1000)
    outputs: list[ProductionOutputReceive] = Field(default_factory=list, max_length=50)


class ProductionVoid(ProductionVersion):
    reason: str = Field(min_length=3, max_length=2000)


class ContactIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    phones: list[str] = Field(default_factory=list, max_length=10)
    note: str = Field(default="", max_length=1000)


class Confirmation(BaseModel):
    """Xác nhận khi trùng số điện thoại với khách khác: vẫn tạo riêng, kèm lý do."""

    mode: Literal["CREATE_SEPARATE"]
    reason: str = Field(min_length=3, max_length=500)


class CustomerIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["CA_NHAN", "CONG_TY"] = "CA_NHAN"
    name: str = Field(min_length=1, max_length=300)
    tax_code: str = ""
    phones: list[str] = Field(default_factory=list, max_length=10)
    email: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=2000)
    contacts: list[ContactIn] = Field(default_factory=list, max_length=50)
    allow_debt: bool = False
    is_wholesale: bool = False
    credit_limit: int = Field(default=0, ge=0)
    due_days: int = Field(default=30, ge=0, le=180)
    is_test: bool = False


class CustomerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer: CustomerIn
    confirmation: Confirmation | None = None


class CustomerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: int
    kind: Literal["CA_NHAN", "CONG_TY"] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=300)
    tax_code: str | None = None
    phones: list[str] | None = Field(default=None, max_length=10)
    email: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=2000)
    contacts: list[ContactIn] | None = Field(default=None, max_length=50)
    allow_debt: bool | None = None
    is_wholesale: bool | None = None
    credit_limit: int | None = Field(default=None, ge=0)
    due_days: int | None = Field(default=None, ge=0, le=180)
    status: Literal["DANG_DUNG", "NGUNG"] | None = None
    confirmation: Confirmation | None = None
    reason: str = Field(default="", max_length=500)


class ContactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    phones: list[str]
    note: str


class CustomerOut(BaseModel):
    code: str
    kind: str
    name: str
    tax_code: str
    phones: list[str]
    email: str
    address: str
    note: str
    contacts: list[ContactOut]
    allow_debt: bool
    is_wholesale: bool = False
    is_walk_in: bool = False
    credit_limit: int
    due_days: int = 30
    status: str
    old_codes: list[str]
    is_test: bool
    version: int


class Warning(BaseModel):
    code: str
    customer: str


class CustomerResult(BaseModel):
    customer: CustomerOut
    warnings: list[Warning] = Field(default_factory=list)


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(pattern=r"^(?:TD-\d{4,}|MAY-CU-CARE)$")
    name: str = Field(min_length=1, max_length=300)
    group_name: str = Field(default="", max_length=100)
    unit: str = Field(default="cái", min_length=1, max_length=32)
    warranty_months: int = Field(default=0, ge=0, le=60, strict=True)
    track_serial: bool = False
    sale_price: int = Field(default=0, ge=0)
    wholesale_price: int = Field(default=0, ge=0)
    is_test: bool = False


class ProductPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: int
    name: str | None = Field(default=None, min_length=1, max_length=300)
    group_name: str | None = Field(default=None, max_length=100)
    unit: str | None = Field(default=None, min_length=1, max_length=32)
    warranty_months: int | None = Field(default=None, ge=0, le=60, strict=True)
    track_serial: bool | None = None
    sale_price: int | None = Field(default=None, ge=0)
    wholesale_price: int | None = Field(default=None, ge=0)
    active: bool | None = None

    @field_validator('warranty_months')
    @classmethod
    def warranty_not_null(cls, value):
        if value is None:
            raise ValueError('Số tháng bảo hành phải là số nguyên từ 0 đến 60.')
        return value


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    group_name: str
    unit: str
    warranty_months: int = 0
    track_serial: bool = False
    sale_price: int
    wholesale_price: int = 0
    active: bool
    is_test: bool
    version: int


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(pattern=r"^[a-z0-9._-]{3,32}$")
    full_name: str = Field(min_length=1, max_length=200)
    password: str
    roles: list[str] = Field(min_length=1)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    full_name: str
    roles: list[str]
    active: bool


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class WarehouseIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=1, max_length=16, pattern=r"^K[0-9]+$")
    name: str = Field(min_length=1, max_length=300)
    address: str = Field(default="", max_length=2000)
    active: bool = True
    kind: Literal['KHO', 'THO', 'LOI'] = 'KHO'
    supplier_hold: bool = False
    recovered_only: bool = False
    holder_id: int | None = Field(default=None, ge=1)


class WarehousePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: int = Field(ge=1)
    name: str = Field(default="", min_length=1, max_length=300)
    address: str = Field(default="", max_length=2000)
    active: bool = True
    kind: Literal['KHO', 'THO', 'LOI'] = 'KHO'
    supplier_hold: bool = False
    recovered_only: bool = False
    holder_id: int | None = Field(default=None, ge=1)


class WarehouseOut(WarehouseIn):
    model_config = ConfigDict(from_attributes=True)
    version: int


class SupplierIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=300)
    tax_code: str = ""
    phones: list[str] = Field(default_factory=list, max_length=10)
    address: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=2000)
    active: bool = True


class SupplierPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: int = Field(ge=1)
    name: str = Field(default="", min_length=1, max_length=300)
    tax_code: str = ""
    phones: list[str] = Field(default_factory=list, max_length=10)
    address: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=2000)
    active: bool = True


class SupplierOut(SupplierIn):
    model_config = ConfigDict(from_attributes=True)
    code: str
    version: int


StockKind = Literal["PN", "PX", "CK", "KK"]
StockStatus = Literal["NHAP", "DA_GHI", "DA_HUY"]


class StockDocLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    product_code: str = Field(min_length=1, max_length=16)
    qty: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    unit_cost: int | None = Field(default=None, strict=True, ge=0, le=9223372036854775807)
    serial: str | None = Field(default=None, max_length=200)
    note: str = Field(default="", max_length=2000)


class StockDocIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: StockKind
    warehouse_code: str = Field(min_length=1, max_length=16)
    to_warehouse_code: str | None = Field(default=None, max_length=16)
    doc_date: date
    supplier_code: str | None = Field(default=None, max_length=16)
    customer_code: str | None = Field(default=None, max_length=16)
    reason: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=2000)
    lines: list[StockDocLineIn] = Field(min_length=1, max_length=1000)


class StockDocPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: int = Field(ge=1)
    kind: StockKind | None = None
    warehouse_code: str | None = Field(default=None, min_length=1, max_length=16)
    to_warehouse_code: str | None = Field(default=None, max_length=16)
    doc_date: date | None = None
    supplier_code: str | None = Field(default=None, max_length=16)
    customer_code: str | None = Field(default=None, max_length=16)
    reason: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=2000)
    lines: list[StockDocLineIn] | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode="before")
    @classmethod
    def reject_null_fields(cls, data):
        if isinstance(data, dict):
            for key in ("kind", "warehouse_code", "doc_date", "reason", "note", "lines"):
                if key in data and data[key] is None:
                    raise ValueError("Trường này không được để null: " + key)
        return data


class StockDocCancel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=2000)
    version: int | None = Field(default=None, ge=1)


class StockDocPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int | None = Field(default=None, ge=1)


class StockDocLineOut(StockDocLineIn):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doc_id: int
    line_no: int


class StockDocOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_kind: str | None = None
    number: str
    kind: StockKind
    warehouse_code: str
    to_warehouse_code: str | None
    doc_date: date
    supplier_code: str | None
    customer_code: str | None
    reason: str
    note: str
    status: StockStatus
    created_by: int
    created_at: datetime
    posted_by: int | None
    posted_at: datetime | None
    void_reason: str
    version: int
    lines: list[StockDocLineOut]


class StockMinLevelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_qty: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    # 0 là phiên bản của mức chưa được đặt; bản ghi đầu tiên sẽ có version=1.
    version: int = Field(ge=0)


ServiceKind = Literal["SUA_TAI_CHO", "MANG_VE", "BAO_HANH", "MUC_DINH_KY"]
ServicePriority = Literal["KHAN", "GAP", "THUONG"]
ServiceStatus = Literal["MOI", "DA_GIAO", "DA_NHAN", "DA_HEN", "DANG_LAM", "CHO_LINH_KIEN", "TAM_DUNG", "HOAN_THANH", "DA_DONG", "KHONG_LAM_DUOC", "DA_HUY"]


AppointmentSlot = Literal["SANG", "CHIEU", "GIO"]


class ServiceTicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_code: str = Field(min_length=1, max_length=16)
    site_id: int | None = Field(default=None, ge=1)
    serial: str | None = Field(default=None, max_length=64)
    new_machine: 'EquipmentIn | None' = None
    kind: ServiceKind | None = None
    priority: ServicePriority = "THUONG"
    symptom: str = Field(min_length=3, max_length=4000)

    warranty_of_id: int | None = Field(default=None, ge=1)
    appointment_at: AwareDatetime | None = None
    appointment_slot: AppointmentSlot | None = None

    @field_validator('kind', mode='before')
    @classmethod
    def blank_kind(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode='after')
    def warranty_kind(self):
        if self.new_machine is not None and self.serial and self.serial.strip():
            raise ValueError('Chọn máy có sẵn hoặc tạo máy mới, không chọn cả hai.')
        if self.kind != 'BAO_HANH' and self.warranty_of_id is not None:
            raise ValueError('Chỉ phiếu Bảo hành được chọn phiếu trước.')
        return self


class ServiceWarrantyLink(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    warranty_of_id: int | None = Field(default=None, ge=1)
    version: int | None = Field(default=None, ge=1)
    note: str = Field(default='', max_length=2000)


class ServiceKindSet(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    kind: ServiceKind
    version: int | None = Field(default=None, ge=1)


class RecoveredPartIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    product_code: str = Field(min_length=1, max_length=16)
    qty: int = Field(strict=True, gt=0, le=2147483647)
    note: str = Field(min_length=1, max_length=2000)
    version: int | None = Field(default=None, ge=1)


class RecoveredPartReceive(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    warehouse_code: str | None = Field(default=None, max_length=16)
    version: int | None = Field(default=None, ge=1)


class RecoveredPartOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    ticket_id: int
    product_code: str
    qty: int
    note: str
    holder_id: int
    status: str
    warehouse_code: str | None
    stock_doc_id: int | None
    received_by: int | None
    received_at: datetime | None
    void_reason: str
    created_by: int
    created_at: datetime
    version: int


class ServiceAssign(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    assignee_id: int = Field(ge=1)
    version: int | None = Field(default=None, ge=1)
    note: str = Field(default="", max_length=2000)


class ServiceTransition(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    to_status: ServiceStatus

    @field_validator('to_status', mode='before')
    @classmethod
    def reject_removed_status(cls, value):
        if value == 'KHACH_HEN_SAU':
            from .errors import BusinessError
            raise BusinessError('BAD_TRANSITION', 'Trạng thái này không còn được sử dụng.', status=409)
        return value
    hold_reason: str = Field(default="", max_length=24)
    version: int | None = Field(default=None, ge=1)
    note: str = Field(default="", max_length=2000)
    appointment_at: AwareDatetime | None = None
    appointment_slot: AppointmentSlot | None = None


class ServiceNoShow(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int | None = Field(default=None, ge=1)
    note: str = Field(default='', max_length=2000)
    appointment_at: AwareDatetime | None = None
    appointment_slot: AppointmentSlot | None = None


class ServiceVisitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    ticket_id: int
    technician_id: int
    started_at: datetime
    ended_at: datetime | None
    outcome: str | None
    note: str
    next_appointment_at: datetime | None
    created_at: datetime
    version: int


class ServiceReason(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(default="", max_length=2000)
    version: int | None = Field(default=None, ge=1)


class ServiceStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    from_status: str | None
    to_status: str
    actor_id: int
    assignee_id: int | None
    note: str
    at: datetime


class ServiceTicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    split_from_id: int | None = None

    id: int
    number: str
    customer_code: str
    site_id: int | None
    serial: str | None
    kind: ServiceKind | None
    warranty_of_id: int | None
    warranty_basis: Literal['PHIEU_TRUOC','MAY_CON_HAN','HET_HAN'] | None
    priority: ServicePriority
    symptom: str
    status: ServiceStatus
    assignee_id: int | None
    appointment_at: datetime | None
    appointment_slot: AppointmentSlot | None
    due_at: datetime | None
    status_reason: str
    hold_reason: str
    transfer_request: str
    billing: Literal["THU_TIEN", "MIEN_PHI"] | None
    free_reason: str
    subtotal: int | None
    vat_total: int | None
    total: int | None
    receivable: int | None
    repaired_by: int | None
    quote_approved_at: datetime | None = None
    quote_approved_by: int | None = None
    promised_return_on: date | None = None
    declined_at: datetime | None = None
    counter_intake: bool = False
    tech_created: bool = False
    lead_source: str = ''
    confirmed_at: datetime | None = None
    confirmed_by: int | None = None
    warranty_months: Literal[0,1,2,3,6,12] | None = None
    warranty_scope: str | None = None
    priced_at: datetime | None
    created_by: int
    created_at: datetime
    version: int


class ServiceLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["PHI", "VAT_TU"]
    product_code: str | None = Field(default=None, max_length=16)
    warehouse_code: str | None = Field(default=None, max_length=16)
    stock_doc_id: int | None = Field(default=None, ge=1)
    description: str = Field(default="", max_length=500)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    unit_price: int = Field(strict=True, ge=0, le=10_000_000_000)
    vat_rate: Literal[0, 5, 8, 10] = Field(default_factory=_vat_now)
    # Giá đã gồm VAT (thợ gõ tiền thu, giá mực hợp đồng): VAT = gross − amount nếu lệch công thức ≤ 1 đồng.
    gross: int | None = Field(default=None, strict=True, ge=0, le=20_000_000_000)


class ServiceLineOut(ServiceLineIn):
    model_config = ConfigDict(from_attributes=True)

    id: int
    line_no: int
    amount: int
    vat_amount: int
    stock_doc_id: int | None


class ServiceCharges(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    billing: Literal["THU_TIEN", "MIEN_PHI"]
    billing_reason: str = Field(default='', max_length=2000)
    # Đổi bảo hành sang Có thu tiền kèm đánh dấu máy hết quyền bảo hành (TUẤN 19/11/2026).
    void_machine_warranty: bool = False
    free_reason: str = Field(default="", max_length=2000)
    lines: list[ServiceLineIn] = Field(default_factory=list, max_length=200)
    version: int | None = Field(default=None, ge=1)


class ServiceTicketDetail(ServiceTicketOut):
    steps: list[ServiceStepOut]
    lines: list[ServiceLineOut]


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    entity: str
    entity_id: str
    tag: str
    filename: str
    content_type: str
    size: int
    width: int | None
    height: int | None
    hidden: bool
    hidden_reason: str
    created_by: int
    created_at: datetime
    version: int


class CustomerSiteIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    address: str = Field(default="", max_length=2000)
    contact_name: str = Field(default="", max_length=200)
    contact_phone: str = Field(default="", max_length=32)
    note: str = Field(default="", max_length=2000)
    active: bool = True


class CustomerSitePatch(CustomerSiteIn):
    version: int = Field(ge=1)
    name: str = Field(default="", min_length=1, max_length=200)


class CustomerSiteOut(CustomerSiteIn):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_code: str
    version: int
    created_by: int
    created_at: datetime
    updated_at: datetime


class EquipmentFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Máy có trong Hàng hóa: product_code. Máy ngoài danh mục: product_code trống và model_name là tên máy.
    product_code: str | None = Field(default=None, min_length=1, max_length=16)
    model_name: str = Field(default="", max_length=160)
    customer_code: str | None = Field(default=None, min_length=1, max_length=16)
    site_id: int | None = Field(default=None, ge=1)
    warranty_until: date | None = None
    support_until: date | None = None
    condition: Literal["MOI", "CU"] = "MOI"
    note: str = Field(default="", max_length=2000)
    active: bool = True


    @field_validator('product_code', 'customer_code', 'site_id', 'warranty_until', 'support_until', mode='before')
    @classmethod
    def blank_optional(cls, value):
        return None if value == '' else value



class EquipmentIn(EquipmentFields):
    serial: str = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def product_or_model(self):
        if not self.product_code and not self.model_name:
            raise ValueError('Cần chọn mã hàng hoặc nhập tên máy.')
        return self

    @field_validator('serial', mode='before')
    @classmethod
    def normalize_serial(cls, value):
        return ''.join(value.split()).upper() if isinstance(value, str) else value


# Resolve the nested intake model after EquipmentIn is defined.
ServiceTicketIn.model_rebuild()


class ServiceMachineSet(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1)
    serial: str | None = Field(default=None, max_length=64)
    new_machine: EquipmentIn | None = None

    @model_validator(mode='after')
    def one_machine(self):
        if self.new_machine is not None and self.serial and self.serial.strip():
            raise ValueError('Chọn máy có sẵn hoặc tạo máy mới, không chọn cả hai.')
        return self


class EquipmentPatch(EquipmentFields):
    version: int = Field(ge=1)


class EquipmentOut(EquipmentFields):
    model_config = ConfigDict(from_attributes=True)

    serial: str
    custody_location: str
    custody_holder_id: int | None
    custody_ticket_id: int | None
    warranty_void_on: date | None = None
    warranty_void_reason: str = ''
    warranty_void_ticket_id: int | None = None
    version: int
    created_by: int
    created_at: datetime
    updated_at: datetime


class QuoteLineIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    product_code: str | None = Field(default=None, max_length=16)
    description: str = Field(default='', max_length=1000)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    unit: str = Field(default='', max_length=32)
    unit_price: int | None = Field(default=None, strict=True, ge=0, le=9_223_372_036_854_775_807)
    vat_rate: int = Field(default_factory=_vat_now, strict=True)

    @field_validator('vat_rate')
    @classmethod
    def allowed_vat(cls, value):
        from .models import VAT_RATES
        if value not in VAT_RATES:
            raise ValueError('VAT phải là 0, 5, 8 hoặc 10%.')
        return value

    @field_validator('product_code', mode='before')
    @classmethod
    def blank_product(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class OrderPricing(BaseModel):
    price_includes_vat: bool = False
    discount_amount: int = Field(default=0, strict=True, ge=0, le=9_223_372_036_854_775_807)


# Nguồn khách cho Growth OS (TUẤN duyệt 16/11/2026): không bắt buộc; chuỗi rỗng = chưa rõ (None).
LEAD_SOURCES = ('WEB', 'GOOGLE_MAPS', 'FACEBOOK', 'ZALO', 'SHOPEE', 'TIKTOK_SHOP', 'KHACH_CU', 'GIOI_THIEU', 'CUA_HANG', 'KHAC')


def _lead_text(value, upper=False):
    if value is None:
        return None
    text = ' '.join(str(value).split())
    return (text.upper() if upper else text) or None


class LeadIn(BaseModel):
    lead_source: str | None = None
    campaign_code: str | None = Field(default=None, max_length=40)
    lead_ref: str | None = Field(default=None, max_length=40)

    @field_validator('lead_source', mode='before')
    @classmethod
    def known_source(cls, value):
        value = _lead_text(value, upper=True)
        if value is not None and value not in LEAD_SOURCES:
            raise ValueError('Nguồn khách chưa đúng.')
        return value

    @field_validator('campaign_code', mode='before')
    @classmethod
    def upper_campaign(cls, value):
        return _lead_text(value, upper=True)

    @field_validator('lead_ref', mode='before')
    @classmethod
    def clean_ref(cls, value):
        return _lead_text(value)


class OrderLeadIn(LeadIn):
    web_order_ref: str | None = Field(default=None, max_length=60)

    @field_validator('web_order_ref', mode='before')
    @classmethod
    def clean_web_ref(cls, value):
        return _lead_text(value)


class QuoteIn(LeadIn, OrderPricing):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    customer_code: str = Field(min_length=1, max_length=16)
    contact_name: str = Field(default='', max_length=200)
    valid_until: date | None = None
    note: str = Field(default='', max_length=4000)
    lines: list[QuoteLineIn] = Field(default_factory=list, max_length=200)


class QuoteVersion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(strict=True, ge=1)


class QuoteUpdate(LeadIn, QuoteVersion, OrderPricing):
    customer_code: str | None = Field(default=None, min_length=1, max_length=16)
    contact_name: str | None = Field(default=None, max_length=200)
    valid_until: date | None = None
    note: str | None = Field(default=None, max_length=4000)
    lines: list[QuoteLineIn] = Field(max_length=200)


class QuoteCancel(QuoteVersion):
    reason: str = Field(default='', max_length=2000)


class QuoteLineOut(QuoteLineIn):
    model_config = ConfigDict(from_attributes=True)
    line_no: int
    unit_price: int
    amount: int
    vat_amount: int


class QuoteOut(LeadIn, OrderPricing):
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    customer_code: str
    contact_name: str
    valid_until: date
    status: str
    note: str
    cancel_reason: str
    replaced_by_id: int | None
    subtotal: int
    vat_total: int
    total: int
    created_by: int
    created_at: datetime
    version: int
    lines: list[QuoteLineOut]


class SalesOrderLineIn(QuoteLineIn):
    kind: Literal['HANG', 'KHAC']
    warehouse_code: str | None = Field(default=None, max_length=16)
    # Serial máy ghi sẵn (mã có theo dõi serial); lúc giao tự điền.
    serials: list[str] = Field(default_factory=list, max_length=200)
    # Tặng kèm / gắn kèm: chỉ cho dòng hàng, đơn giá luôn 0.
    is_gift: bool = False

    @field_validator('warehouse_code', mode='before')
    @classmethod
    def blank_warehouse(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class SalesOrderTerms(BaseModel):
    fulfillment: Literal['TAI_QUAY','KHACH_LAY_SAU','THO_GIAO','VAN_CHUYEN'] = 'TAI_QUAY'
    payment_term: Literal['TRA_NGAY','DAT_COC','CONG_NO'] = 'TRA_NGAY'
    due_days: int = Field(default=30, ge=0, le=180)
    deposit_amount: int | None = Field(default=None, strict=True, ge=0, le=9_223_372_036_854_775_807)


class SalesOrderShipTo(BaseModel):
    """Giao tới (TUẤN duyệt 23/12/2026): địa điểm đã lưu của khách, SĐT người nhận, lưu địa chỉ gõ tay thành địa điểm."""
    delivery_site_id: int | None = Field(default=None, gt=0)
    recipient_phone: str | None = Field(default=None, max_length=32, pattern=r'^[0-9+().\s-]*$')
    save_site: bool = False
    site_name: str = Field(default='', max_length=200)


class SalesOrderIn(OrderLeadIn, SalesOrderTerms, OrderPricing, SalesOrderShipTo):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    customer_code: str = Field(min_length=1, max_length=16)
    promised_date: date | None = None
    contact_name: str = Field(default='', max_length=200)
    delivery_address: str | None = Field(default=None, max_length=2000)
    note: str = Field(default='', max_length=4000)
    lines: list[SalesOrderLineIn] = Field(default_factory=list, max_length=200)
    # Kèm hàng bán từ phiếu dịch vụ: nối sẵn đơn với phiếu cùng chuyến.
    service_ticket_id: int | None = Field(default=None, gt=0)
    # Người bán khi lập hộ (TUẤN duyệt 29/12/2026); trống = người lập.
    seller_id: int | None = Field(default=None, gt=0)


class SalesOrderVersion(QuoteVersion):
    pass


class SalesOrderPromise(SalesOrderVersion):
    promised_date: date | None


class SalesOrderCancel(SalesOrderVersion):
    reason: str = Field(default='', max_length=2000)


class SalesOrderFromQuote(OrderLeadIn, SalesOrderTerms, QuoteVersion, SalesOrderShipTo):
    """version là phiên bản báo giá; warehouses ánh xạ line_no sang kho xuất."""
    warehouses: dict[Annotated[int, Field(ge=1)], Annotated[str, Field(max_length=16)]] = Field(default_factory=dict, max_length=200)
    promised_date: date | None = None
    contact_name: str | None = Field(default=None, max_length=200)
    delivery_address: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=4000)


class SalesOrderOptions(SalesOrderVersion):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    fulfillment: Literal['TAI_QUAY','KHACH_LAY_SAU','THO_GIAO','VAN_CHUYEN'] | None = None
    payment_term: Literal['TRA_NGAY','DAT_COC','CONG_NO'] | None = None
    due_days: int | None = Field(default=None, ge=0, le=180)
    deposit_amount: int | None = Field(default=None, strict=True, ge=0, le=9_223_372_036_854_775_807)


class SalesOrderConfirm(SalesOrderVersion):
    credit_override_reason: str = Field(default='', max_length=2000)
    # Lý do bán dưới giá vốn (TUẤN 11/11/2026); bắt buộc khi có dòng dưới vốn, trừ giám đốc.
    below_cost_reason: str = Field(default='', max_length=500)


class SalesOrderUpdate(OrderLeadIn, SalesOrderOptions, OrderPricing, SalesOrderShipTo):
    promised_date: date | None = None
    contact_name: str | None = Field(default=None, max_length=200)
    delivery_address: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=4000)
    lines: list[SalesOrderLineIn] = Field(max_length=200)
    seller_id: int | None = Field(default=None, gt=0)


class SalesOrderLineOut(SalesOrderLineIn):
    closed_qty: Decimal = Decimal(0)
    model_config = ConfigDict(from_attributes=True)
    line_no: int
    unit_price: int
    amount: int
    vat_amount: int
    stock_doc_id: int | None


class SalesOrderOut(OrderLeadIn, SalesOrderTerms, OrderPricing):
    delivery_assignee_id: int | None = None
    delivery_assigned_at: datetime | None = None
    service_ticket_id: int | None = None
    credit_override_by: int | None
    credit_override_reason: str
    seller_id: int | None = None
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    customer_code: str
    quote_id: int | None
    promised_date: date | None = None
    contact_name: str
    delivery_address: str
    delivery_site_id: int | None = None
    recipient_phone: str = ''
    note: str
    status: str
    cancel_reason: str
    subtotal: int
    vat_total: int
    total: int
    receivable: int | None
    confirmed_at: datetime | None
    confirmed_by: int | None
    delivered_at: datetime | None
    delivered_by: int | None
    created_by: int
    created_at: datetime
    version: int
    lines: list[SalesOrderLineOut]


class SalesReceiptReport(QuoteVersion):
    method: Literal['TIEN_MAT', 'CHUYEN_KHOAN']
    amount: int = Field(strict=True, gt=0, le=9_223_372_036_854_775_807)
    received_at: date | None = None
    note: str = Field(default='', max_length=4000)


class CustomerReceiptReport(BaseModel):
    """Báo thu theo khách: một số tiền tổng, app chia vào chứng từ cũ trước."""
    model_config = ConfigDict(extra='forbid')
    method: Literal['TIEN_MAT', 'CHUYEN_KHOAN']
    amount: int = Field(strict=True, gt=0, le=9_223_372_036_854_775_807)
    received_at: date | None = None
    note: str = Field(default='', max_length=4000)
    expected_total: int | None = None
    confirm_now: bool = False  # 30/11/2026: GĐ/KT đã thấy tiền trên sao kê, xác nhận luôn (chỉ chuyển khoản)
    bank_ref: str = Field(default='', max_length=200)


class SalesReceiptDecision(QuoteVersion):
    reason: str = Field(default='', max_length=2000)


class SalesReceiptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    order_id: int | None
    ticket_id: int | None
    opening_id: int | None = None
    cash_doc_id: int | None
    method: str
    amount: int
    received_at: date
    note: str
    status: str
    reason: str
    reported_by: int
    reported_at: datetime
    decided_by: int | None
    decided_at: datetime | None
    replaced_by_id: int | None = None
    version: int


class SalesReceiptBalance(BaseModel):
    refunded: int = 0
    receivable: int | None
    paid: int
    pending: int
    remaining: int
    advance: int = 0
    available: int = 0


class SalesOrderReceipts(BaseModel):
    balance: SalesReceiptBalance
    receipts: list[SalesReceiptOut]


class SalesReceivableOut(BaseModel):
    due_date: date | None = None
    overdue_days: int = 0
    order: SalesOrderOut
    balance: SalesReceiptBalance
    days: int


class FundIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=300)
    kind: Literal['TIEN_MAT', 'NGAN_HANG']
    bank_name: str = Field(default='', max_length=300)
    account_no: str = Field(default='', max_length=100)
    bank_bin: str = Field(default='', max_length=8, pattern=r'^([0-9]{6})?$')
    account_name: str = Field(default='', max_length=100)
    note: str = Field(default='', max_length=2000)
    active: bool = True


class FundPatch(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(strict=True, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=300)
    kind: Literal['TIEN_MAT', 'NGAN_HANG'] | None = None
    bank_name: str | None = Field(default=None, max_length=300)
    account_no: str | None = Field(default=None, max_length=100)
    bank_bin: str | None = Field(default=None, max_length=8, pattern=r'^([0-9]{6})?$')
    account_name: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=2000)
    active: bool | None = None


class CashCategoryIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=300)
    direction: Literal['THU', 'CHI']
    note: str = Field(default='', max_length=2000)
    active: bool = True
    pl_kind: Literal['CHI_PHI', 'KHONG_TINH', 'CHU_SO_HUU'] = 'CHI_PHI'
    pl_group: str = Field(default='', max_length=100)


class CashCategoryPatch(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(strict=True, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=300)
    direction: Literal['THU', 'CHI'] | None = None
    note: str | None = Field(default=None, max_length=2000)
    active: bool | None = None
    pl_kind: Literal['CHI_PHI', 'KHONG_TINH', 'CHU_SO_HUU'] | None = None
    pl_group: str | None = Field(default=None, max_length=100)


class CashDocIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    kind: Literal['PT','PC','CQ']
    doc_date: date
    fund_code: str = Field(min_length=1, max_length=32)
    to_fund_code: str | None = Field(default=None, max_length=32)
    category_code: str | None = Field(default=None, max_length=32)
    amount: int = Field(strict=True, gt=0, le=9_223_372_036_854_775_807)
    customer_code: str | None = Field(default=None, max_length=16)
    supplier_code: str | None = Field(default=None, max_length=16)
    partner_name: str = Field(default='', max_length=300)
    description: str = Field(default='', max_length=4000)
    is_opening: bool = False
    source_type: str | None = Field(default=None, max_length=64)
    source_id: str | None = Field(default=None, max_length=64)

    @field_validator('to_fund_code','category_code','customer_code','supplier_code','source_type','source_id',mode='before')
    @classmethod
    def empty_to_none(cls,value):
        return None if isinstance(value,str) and not value.strip() else value


class CashDocPatch(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(strict=True, ge=1)
    kind: Literal['PT','PC','CQ'] | None = None
    doc_date: date | None = None
    fund_code: str | None = Field(default=None,min_length=1,max_length=32)
    to_fund_code: str | None = Field(default=None,max_length=32)
    category_code: str | None = Field(default=None,max_length=32)
    amount: int | None = Field(default=None,strict=True,gt=0,le=9_223_372_036_854_775_807)
    customer_code: str | None = Field(default=None,max_length=16)
    supplier_code: str | None = Field(default=None,max_length=16)
    partner_name: str | None = Field(default=None,max_length=300)
    description: str | None = Field(default=None,max_length=4000)
    is_opening: bool | None = None


class CashDocCancel(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)
    version: int = Field(strict=True,ge=1)
    reason: str = Field(min_length=1,max_length=2000)


class ServiceReceivableOut(ServiceTicketOut):
    paid: int
    pending: int
    remaining: int


class CashCorrectionIn(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)
    version: int = Field(strict=True,ge=1)
    reason: str = Field(min_length=1,max_length=2000)
    new_amount: int = Field(strict=True,gt=0,le=9_223_372_036_854_775_807)
    new_fund_code: str | None = Field(default=None,min_length=1,max_length=32)
    new_category_code: str | None = Field(default=None,min_length=1,max_length=32)
    new_description: str | None = Field(default=None,max_length=4000)


class PurchaseOrderLineIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    product_code: str = Field(min_length=1, max_length=32)
    warehouse_code: str = Field(min_length=1, max_length=16)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    unit_cost: int = Field(strict=True, ge=0, le=9_223_372_036_854_775_807)
    vat_rate: Literal[0, 5, 8, 10] = Field(default_factory=_vat_now)


class PurchaseOrderIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    supplier_code: str = Field(min_length=1, max_length=16)
    order_date: date
    expected_date: date | None = None
    note: str = Field(default='', max_length=4000)
    price_includes_vat: bool = False
    lines: list[PurchaseOrderLineIn] = Field(default_factory=list, max_length=500)


class PurchaseOrderUpdate(PurchaseOrderIn):
    version: int = Field(strict=True, ge=1)


class PurchaseOrderVersion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(strict=True, ge=1)


class PurchaseOrderCancel(PurchaseOrderVersion):
    reason: str = Field(default='', max_length=2000)


class PurchaseOrderLineOut(PurchaseOrderLineIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_no: int
    entered_price: int | None = None
    amount: int
    vat_amount: int
    received_qty: Decimal


class PurchaseOrderOut(PurchaseOrderIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    status: str
    subtotal: int
    vat_total: int
    total: int
    created_by: int
    created_at: datetime
    ordered_by: int | None
    ordered_at: datetime | None
    close_reason: str
    cancel_reason: str
    version: int
    lines: list[PurchaseOrderLineOut]


class PurchaseReceiveLineIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    order_line_id: int = Field(strict=True, ge=1)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)


class PurchaseReceiveIn(PurchaseOrderVersion):
    receipt_date: date
    lines: list[PurchaseReceiveLineIn] = Field(min_length=1, max_length=500)


class PurchaseReceiptLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    order_line_id: int
    qty: Decimal
    unit_cost: int
    vat_rate: int
    amount: int
    vat_amount: int


class PurchaseReceiptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    order_id: int
    stock_doc_id: int
    warehouse_code: str
    receipt_date: date
    amount: int
    vat_amount: int
    total: int
    status: str
    created_by: int
    created_at: datetime
    void_reason: str
    voided_by: int | None
    voided_at: datetime | None
    version: int
    lines: list[PurchaseReceiptLineOut]


class SupplierPaymentIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    fund_code: str = Field(min_length=1, max_length=32)
    amount: int = Field(strict=True, gt=0, le=9_223_372_036_854_775_807)
    paid_at: date
    order_id: int | None = Field(default=None, strict=True, ge=1)
    note: str = Field(default='', max_length=4000)


class SupplierOpeningDebtIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    amount: int = Field(strict=True, ge=0, le=9_223_372_036_854_775_807)
    as_of: date
    note: str = Field(default='', max_length=4000)
    version: int = Field(strict=True, ge=0)


class SupplierPaymentOut(SupplierPaymentIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    supplier_code: str
    status: str
    cash_doc_id: int
    created_by: int
    created_at: datetime
    void_reason: str
    voided_by: int | None
    voided_at: datetime | None
    version: int


class SupplierOpeningDebtOut(SupplierOpeningDebtIn):
    model_config = ConfigDict(from_attributes=True)
    supplier_code: str
    created_by: int


class PurchaseReturnLineIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    receipt_line_id: int = Field(strict=True, ge=1)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)


class PurchaseReturnIn(PurchaseOrderVersion):
    return_date: date
    reason: str = Field(default='', max_length=2000)
    lines: list[PurchaseReturnLineIn] = Field(max_length=500)


class PurchaseReturnLineOut(PurchaseReturnLineIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    unit_cost: int
    vat_rate: int
    amount: int
    vat_amount: int


class PurchaseReturnOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    receipt_id: int
    order_id: int
    supplier_code: str
    warehouse_code: str
    stock_doc_id: int
    return_date: date
    reason: str
    amount: int
    vat_amount: int
    total: int
    status: str
    created_by: int
    created_at: datetime
    void_reason: str
    voided_by: int | None
    voided_at: datetime | None
    version: int
    lines: list[PurchaseReturnLineOut]


class PartRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    product_code: str = Field(min_length=1, max_length=16)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    reason: str = Field(default="", max_length=2000)
    version: int = Field(ge=1)


class PartStockIn(BaseModel):
    """Thợ xin hàng mang theo, không gắn phiếu."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    product_code: str = Field(min_length=1, max_length=16)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    reason: str = Field(default="", max_length=2000)


class PartDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=1)
    warehouse_code: str = Field(default="", max_length=16)
    note: str = Field(default="", max_length=2000)


class PartRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    ticket_id: int | None
    requester_id: int
    product_code: str
    qty: Decimal
    reason: str
    status: str
    from_warehouse_code: str | None
    to_warehouse_code: str | None
    routed_warehouse_code: str | None = None
    stock_doc_id: int | None
    decided_by: int | None
    decided_at: datetime | None
    decision_note: str
    created_at: datetime
    version: int


CustodyLocation = Literal['TAI_KHACH', 'THO_GIU', 'KHO_KY_THUAT', 'DOI_TAC']
Accessory = Literal['DAY_NGUON', 'KHAY_GIAY', 'HOP_MUC', 'DAY_USB', 'KHAC']


class CustodyIntake(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1)
    accessories: list[Accessory] = Field(max_length=5)
    accessories_note: str = Field(default='', max_length=2000)
    condition_note: str = Field(default='', max_length=2000)


class WorkshopTripItem(CustodyIntake):
    ticket_id: int = Field(ge=1)
    machine_version: int = Field(ge=1)


class CustodyHandover(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1)
    location: CustodyLocation
    holder_id: int | None = Field(default=None, ge=1)
    partner_name: str = Field(default='', max_length=300)
    expected_back: date | None = None
    accessories: list[Accessory] | None = Field(default=None, max_length=5)
    accessories_note: str | None = Field(default=None, max_length=2000)
    condition_note: str | None = Field(default=None, max_length=2000)


class CustodyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    serial: str
    ticket_id: int
    location: CustodyLocation
    holder_id: int | None
    partner_name: str
    expected_back: date | None
    accessories: list[str]
    accessories_note: str
    condition_note: str
    status: str
    created_by: int
    created_at: datetime
    confirmed_by: int | None
    confirmed_at: datetime | None
    version: int


class CustodyVersion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(ge=1)


class SalesDeliveryLineIn(BaseModel):
    serials: list[str] = Field(default_factory=list, max_length=10000)
    order_line_no: int = Field(gt=0)
    qty: Decimal = Field(ge=0, max_digits=14, decimal_places=3)


class SalesDeliveryIn(SalesOrderVersion):
    carrier_name: str = Field(default='', max_length=200)
    tracking_code: str = Field(default='', max_length=100)
    lines: list[SalesDeliveryLineIn] | None = Field(default=None, max_length=200)
    receiver_name: str = Field(default='', max_length=200)
    note: str = Field(default='', max_length=4000)


class SalesDeliveryLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    order_id: int
    order_line_no: int
    qty: Decimal
    amount: int
    vat_amount: int
    warehouse_code: str | None
    stock_doc_id: int | None


class SalesDeliveryOut(BaseModel):
    carrier_name: str
    tracking_code: str
    model_config = ConfigDict(from_attributes=True)
    id: int
    number: str
    order_id: int
    delivered_at: datetime
    delivered_by: int
    receiver_name: str
    note: str
    subtotal: int
    vat_total: int
    total: int
    status: str
    void_reason: str
    voided_by: int | None
    voided_at: datetime | None
    version: int
    lines: list[SalesDeliveryLineOut]


class SalesCounterSale(SalesReceiptReport):
    delivery_lines: list[SalesDeliveryLineIn] | None = None
    below_cost_reason: str = Field(default='', max_length=500)


class SalesDeliverNow(SalesOrderConfirm):
    """Chốt và giao luôn đơn tại quầy ghi nợ: giao đủ mọi dòng, không báo thu."""
    delivery_lines: list[SalesDeliveryLineIn] | None = None


class SalesDeliveryAssign(SalesOrderVersion):
    assignee_id: int = Field(gt=0)
    service_ticket_id: int | None = Field(default=None, gt=0)
    # Kèm dịch vụ: tạo phiếu dịch vụ mới cùng chuyến (cùng khách, cùng thợ) thay vì chọn phiếu có sẵn.
    new_service_symptom: str | None = Field(default=None, min_length=3, max_length=4000)

    @model_validator(mode='after')
    def one_ticket_source(self):
        if self.service_ticket_id is not None and self.new_service_symptom is not None:
            raise ValueError('Chọn phiếu có sẵn hoặc tạo phiếu mới, không chọn cả hai.')
        return self


class SalesDeliveryMove(SalesOrderVersion):
    lines: list[SalesDeliveryLineIn] = Field(min_length=1, max_length=200)


class SalesDeliveryFailed(SalesOrderVersion):
    reason: Literal['KHACH_VANG','KHACH_TU_CHOI','SAI_DIA_CHI','HEN_LAI','KHAC','DE_NGHI_HUY']
    note: str = Field(default='', max_length=4000)
    promised_date: date | None = None
    new_address: str = Field(default='', max_length=500)


class TechnicianDeliveryIn(SalesDeliveryIn):
    receipt: SalesReceiptReport | None = None


class SalesReturnLineIn(BaseModel):
    serials: list[str] = Field(default_factory=list, max_length=10000)
    model_config = ConfigDict(extra='forbid')
    delivery_id: int = Field(gt=0)
    order_line_no: int = Field(gt=0)
    qty: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    condition: Literal['TOT','LOI'] = 'TOT'
    warehouse_code: str | None = Field(default=None, max_length=16)


class SalesReturnIn(SalesOrderVersion):
    reason: str = Field(min_length=1,max_length=2000)
    lines: list[SalesReturnLineIn] = Field(min_length=1,max_length=200)


class SalesRefundIn(SalesOrderVersion):
    amount: int = Field(strict=True,gt=0,le=9_223_372_036_854_775_807)
    method: Literal['TIEN_MAT','CHUYEN_KHOAN']
    reason: str = Field(min_length=1,max_length=2000)


class WorkshopApproval(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1)
    promised_return_on: date | None = None
    note: str = Field(default='', max_length=2000)


class WorkshopDecline(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1)
    mode: str = 'FULL'
    fee: int = Field(default=0, ge=0)
    reason: str = Field(default='', max_length=2000)


class WorkshopRepair(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1)
    repaired_by: int | None = None
    mode: str = 'FULL'
    reason: str = Field(default='', max_length=2000)
    fault: str = Field(default='', max_length=2000)
    fix: str = Field(default='', max_length=2000)
    warranty_months: int | None = Field(default=None, strict=True)
    warranty_scope: str = Field(default='', max_length=200)


class WorkshopHandover(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(ge=1)
    custody: CustodyHandover
