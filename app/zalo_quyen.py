"""Trợ lý Zalo · Quyền theo vai trò (TUẤN duyệt 27/12/2026, đợt 2, mẫu HNi6fdoz1Z7jiwZH7efLva).

Bảng Vai trò × Nhóm quyền giám đốc tick trên /zalo/tro-ly?tab=quyen. Lưu ở zalo_tro_ly.role_rights
dạng {"nhom": {"vai_tro": true/false}}; ô chưa lưu dùng mặc định bên dưới (= bot như trước khi có bảng).

Cách áp:
- Ô "thu hẹp": quyền app vẫn là giới hạn trên. Bot chỉ dùng nhóm đó khi một trong các vai trò có ô của người hỏi đang bật.
  Người không có vai trò nào có ô trong hàng đó (ví dụ chỉ lễ tân) thì giữ quyền app như cũ.
- Ô "cấp thêm" (mặc định tắt): kinh doanh xem nợ khách mình từng bán; điều phối/kho xem doanh thu cả công ty;
  điều phối ra lệnh đội AI. Chỉ bật khi giám đốc tick.
- Giám đốc luôn đủ quyền, không có ô. Ô khóa (lãi gộp, lương, hỏi ONE...) chỉ để hiện, không lưu.
Bot không bao giờ ghi tiền, kho, công nợ, giá bán, chốt/hủy chứng từ, lương, nhắn khách: các nhóm này không có hàng.
"""
from .audit import record
from .errors import BusinessError
from .models import User, ZaloTroLy

ROLES = {'finance': 'Kế toán', 'sales': 'Kinh doanh', 'dispatcher': 'Điều phối', 'warehouse': 'Kho', 'technician': 'Thợ'}
# Mỗi ô: True/False = có ô tick (giá trị mặc định); 'co' / 'khong' = khóa, chỉ hiện. Thiếu = khóa Không.
GROUPS = {
    'tra_cuu': dict(name='Tra cứu', hint='Tồn kho, mã khách hay đặt, trạng thái đơn/phiếu, bảo hành, việc thợ',
                    cells=dict(finance=True, sales=True, dispatcher=True, warehouse=True, technician=True)),
    'gia': dict(name='Giá bán, giá sửa', hint='Giá danh mục (kinh doanh, kế toán), giá gói sửa theo model',
                cells=dict(finance=True, sales=True, dispatcher=True, warehouse=True, technician=True)),
    'cong_no': dict(name='Công nợ khách', hint='Còn nợ, chứng từ còn nợ. Kinh doanh: chỉ khách mình từng bán',
                    cells=dict(finance=True, sales=False)),
    'doanh_thu': dict(name='Doanh thu, đã thu', hint='Kinh doanh: doanh số đơn của mình. Điều phối, kho: cả công ty',
                      cells=dict(finance=True, sales=True, dispatcher=False, warehouse=False)),
    'phan_tich': dict(name='Phân tích tự do', hint='So kỳ, xếp hạng, tăng giảm vì sao, trong phạm vi các hàng trên',
                      cells=dict(finance=True, sales=True, dispatcher=True, warehouse=True, technician=True)),
    'lai_gop': dict(name='Lãi gộp, giá vốn', hint='Chỉ kế toán và giám đốc, cố định', cells=dict(finance='co')),
    'luong': dict(name='Lương, hoa hồng người khác', hint='Chỉ giám đốc, cố định', cells={}),
    'lap_nhap': dict(name='Lập nháp', hint='Đơn nháp, phiếu dịch vụ nháp, tin gửi khách (người làm tự chốt, tự gửi)',
                     cells=dict(finance=True, sales=True, dispatcher=True)),
    'ra_lenh': dict(name='Ra lệnh đội AI', hint='Giao, đổi thợ phiếu dịch vụ, nhắc người, dời hạn; có Hoàn tác',
                    cells=dict(dispatcher=True)),
    'tong_hop': dict(name='Câu tổng hợp công ty', hint='Ai nợ nhiều nhất, cần nhập gì, hàng tồn lâu, việc quá hạn: app tự tính, chỉ giám đốc', cells={}),
    'hoi_one': dict(name='Hỏi ONE', hint='Câu tổng hợp theo danh mục ONE, chỉ giám đốc', cells={}),
    'phan_tich_sau': dict(name='Phân tích sâu', hint='Bot tự viết truy vấn chỉ đọc trên máy Z2, chỉ giám đốc', cells={}),
}
GRANTS = {('cong_no', 'sales'), ('doanh_thu', 'dispatcher'), ('doanh_thu', 'warehouse'), ('ra_lenh', 'dispatcher')}


def _director(user: User) -> bool:
    return 'director' in (user.roles or [])


def toggles() -> list[tuple[str, str]]:
    return [(g, r) for g, d in GROUPS.items() for r, v in d['cells'].items() if isinstance(v, bool)]


def saved(row: ZaloTroLy | None) -> dict:
    data = (row.role_rights if row is not None else None) or {}
    out = {}
    for g, r in toggles():
        v = (data.get(g) or {}).get(r) if isinstance(data.get(g), dict) else None
        out.setdefault(g, {})[r] = v if isinstance(v, bool) else GROUPS[g]['cells'][r]
    return out


class Rights:
    """Quyền bảng của một người hỏi. `ok(nhom)`: nhóm thu hẹp; `grant(nhom, vai_tro)`: ô cấp thêm."""

    def __init__(self, row: ZaloTroLy | None, user: User):
        self.boss = _director(user)
        self.roles = set(user.roles or [])
        self.table = saved(row)

    def ok(self, group: str) -> bool:
        if self.boss:
            return True
        mine = [r for r, v in GROUPS[group]['cells'].items() if isinstance(v, bool) and (group, r) not in GRANTS and r in self.roles]
        return not mine or any(self.table[group][r] for r in mine)

    def on(self, group: str, role: str) -> bool:
        """Ô của đúng vai trò này đang bật (người phải có vai trò đó)."""
        if self.boss:
            return True
        return role in self.roles and bool(self.table.get(group, {}).get(role))

    def grant(self, group: str, role: str) -> bool:
        return not self.boss and (group, role) in GRANTS and self.on(group, role)


def for_user(session, user: User) -> Rights:
    return Rights(session.get(ZaloTroLy, 1), user)


def matrix(session) -> list[dict]:
    """Dòng cho bảng trên trang: mỗi ô {kind: box|co|khong, on, key}."""
    table = saved(session.get(ZaloTroLy, 1))
    rows = []
    for g, d in GROUPS.items():
        cells = []
        for r in ROLES:
            v = d['cells'].get(r, 'khong')
            if isinstance(v, bool):
                cells.append(dict(kind='box', on=table[g][r], key=f'{g}.{r}', role=ROLES[r], grant=(g, r) in GRANTS))
            else:
                cells.append(dict(kind=v, role=ROLES[r]))
        rows.append(dict(key=g, name=d['name'], hint=d['hint'], cells=cells))
    return rows


def save(session, user: User, ticked: set[str], reset: bool = False) -> dict:
    if not _director(user):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc sửa quyền Trợ lý Zalo.', status=403)
    row = session.get(ZaloTroLy, 1)
    if row is None:
        row = ZaloTroLy(id=1)
        session.add(row)
        session.flush()
    before = saved(row)
    data = {} if reset else {g: {r: f'{g}.{r}' in ticked for r in rs} for g, rs in before.items()}
    row.role_rights = data
    record(session, user, 'zalo_tro_ly.role_rights', 'zalo_tro_ly', '1', before, saved(row))
    session.commit()
    return saved(row)
