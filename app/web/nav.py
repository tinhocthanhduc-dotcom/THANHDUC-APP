"""U1: cấu hình duy nhất cho menu và quyền vào các đường dẫn web.

Prefix khớp ranh giới đường dẫn, ưu tiên mục cụ thể nhất; điều kiện query
phân biệt Sắp hết với Tồn kho. Mục chưa khai báo bị chặn mặc định.
"""
import re
from pydantic import TypeAdapter, ValidationError

from ..errors import BusinessError
from ..security import has_role

# Thứ tự menu: Của tôi → Nghiệp vụ (theo dòng việc hằng ngày) → Quản lý (xem số, chốt tháng) → Thiết lập (ít dùng).
# TUẤN duyệt mẫu 17/11/2026 (menu gọn theo nhóm): bỏ Hằng ngày + Khác, quay lại nhóm gập; mục đầu không tiêu đề.
SECTIONS = ('', 'Nghiệp vụ', 'Quản lý & thiết lập')
GROUPS = (
    {'label': '', 'section': '', 'items': (
        {'label': 'Tổng quan', 'href': '/tong-quan', 'prefixes': ('/tong-quan',), 'roles': ('finance',)},
        # Số liệu (gọn trang chính 19/11/2026): 3 khối số dời từ Tổng quan, trên menu quantri.*.
        {'label': 'Số liệu', 'href': '/so-lieu', 'prefixes': ('/so-lieu',), 'roles': ('finance',), 'hidden': True, 'highlight': '/tong-quan'},
        # Đợt 4 rà soát (TUẤN duyệt 16/11/2026): mọi việc chờ giám đốc duyệt ở một trang (app/director_approvals.py).
        {'label': 'Chờ anh duyệt', 'href': '/cho-anh-duyet', 'prefixes': ('/cho-anh-duyet',), 'roles': ('director',)},
        {'label': 'Việc của tôi', 'href': '/viec-cua-toi', 'prefixes': ('/viec-cua-toi', '/giu-may', '/giao-don', '/tho-tra-hang'), 'roles': ('technician', 'sales', 'warehouse', 'dispatcher', 'reception', 'finance')},
        # Đợt 2 rà soát (TUẤN duyệt 16/11/2026): 4 hộp tin Zalo gom thành một mục, tab theo quyền (app/web/hubs.py).
        {'label': 'Hộp Zalo', 'href': '/hop-zalo', 'prefixes': ('/hop-zalo',), 'roles': ('sales', 'finance', 'dispatcher')},
        # Tất cả tin Zalo (TUẤN duyệt mẫu zalo.quanlythanhduc.com 19/11/2026): lịch sử theo hội thoại; kế toán không vào.
        {'label': 'Tất cả tin Zalo', 'href': '/zalo/hop-thu', 'prefixes': ('/zalo/hop-thu',), 'roles': ('sales', 'dispatcher'), 'hidden': True, 'highlight': '/hop-zalo'},
        # Trả lời tự động Zalo (TUẤN duyệt mẫu 19/11/2026): chỉ giám đốc cài.
        {'label': 'Trả lời tự động', 'href': '/zalo/tu-tra-loi', 'prefixes': ('/zalo/tu-tra-loi',), 'roles': ('director',), 'hidden': True, 'highlight': '/hop-zalo'},
        # Màn giao hàng mở từ Việc của tôi hoặc từ đơn: thủ kho và kinh doanh (Đợt 1b), menu sáng Việc của tôi (không sáng Danh mục › Kho).
        {'label': 'Giao hàng', 'href': '/kho/giao', 'prefixes': ('/kho/giao',), 'roles': ('warehouse', 'sales'), 'hidden': True, 'highlight': '/viec-cua-toi'},
        # Menu gọn 17/11/2026: nhóm Khách hàng chỉ có một mục nên thành mục đầu menu.
        {'label': 'Khách hàng', 'href': '/khach-hang', 'prefixes': ('/khach-hang',), 'roles': ('dispatcher', 'reception', 'sales', 'finance')},
        # B7 Dọn khách (TUẤN duyệt mẫu 09/12/2026): kinh doanh/kế toán xem + điền thiếu; chỉ giám đốc gộp (kiểm ở app/customer_cleanup.py).
        {'label': 'Dọn khách', 'href': '/khach-hang/don-dep', 'prefixes': ('/khach-hang/don-dep',), 'roles': ('sales', 'finance'), 'hidden': True, 'highlight': '/khach-hang'},
        # Tạo mới nhanh trong cửa sổ: quyền thật theo từng loại kiểm ở quick_create (như form đầy đủ).
        {'label': 'Tạo mới nhanh', 'href': '/tao-nhanh/khach', 'prefixes': ('/tao-nhanh',), 'roles': ('dispatcher', 'reception', 'sales', 'finance', 'warehouse'), 'hidden': True},
        {'label': 'Hôm nay', 'href': '/tho', 'prefixes': ('/tho',), 'roles': ('technician',), 'technician_page': True},
        # Đổi hình thức báo thu (07/11/2026): quyền thật theo trạng thái BT kiểm ở sales_receipts.check_switch.
        {'label': 'Đổi hình thức báo thu', 'href': '/doi-hinh-thuc-bao-thu', 'prefixes': ('/doi-hinh-thuc-bao-thu',),
         'roles': ('technician','dispatcher','reception','sales','warehouse','finance','director','admin'), 'hidden': True},
        # Sửa báo thu đã xác nhận (12/11/2026): chỉ giám đốc, mở từ thẻ báo thu.
        {'label': 'Sửa báo thu', 'href': '/sua-bao-thu', 'prefixes': ('/sua-bao-thu',), 'roles': ('director',), 'hidden': True},
        # QR chuyển khoản VietQR (08/11/2026): mọi người đăng nhập; quyền thật theo chứng từ gốc trong app/web/qr.py.
        {'label': 'QR chuyển khoản', 'href': '/qr', 'prefixes': ('/qr',),
         'roles': ('technician','dispatcher','reception','sales','warehouse','finance','director','admin'), 'hidden': True},
        # Hộp xem nhanh phiếu (07/11/2026): quyền thật theo trang đầy đủ của từng phiếu, kiểm trong quick_view.
        {'label': 'Xem nhanh phiếu', 'href': '/xem-nhanh', 'prefixes': ('/xem-nhanh',),
         'roles': ('technician','dispatcher','reception','sales','warehouse','finance','director','admin'), 'hidden': True},
    )},
    {'label': 'Bán hàng', 'section': 'Nghiệp vụ', 'items': (
        # Đợt 3 rà soát (TUẤN duyệt 16/11/2026): mọi báo giá ở một mục, tab theo quyền (app/web/hubs.py).
        {'label': 'Báo giá', 'href': '/cac-bao-gia', 'prefixes': ('/cac-bao-gia',), 'roles': ('sales', 'finance', 'dispatcher', 'reception')},
        {'label': 'Báo giá hàng hóa', 'href': '/bao-gia', 'prefixes': ('/bao-gia',), 'roles': ('sales', 'finance'), 'hidden': True, 'highlight': '/cac-bao-gia'},
        {'label': 'Đơn bán', 'href': '/don-ban', 'prefixes': ('/don-ban','/tra-hang'), 'roles': ('sales', 'warehouse', 'finance')},
        # Bảng giá chung (TUẤN duyệt 14/11/2026): mọi bộ phận xem giá; chỉ giám đốc sửa (kiểm ở app/price_book.py).
        {'label': 'Bảng giá', 'href': '/bang-gia', 'prefixes': ('/bang-gia', '/tra-gia'), 'roles': ('sales', 'dispatcher', 'reception', 'finance', 'warehouse', 'technician')},
        # Trợ lý Zalo (TUẤN duyệt 05/11/2026): đơn nháp trợ lý lập từ tin Zalo, kinh doanh kiểm và chốt.
        # TUẤN duyệt 06/11/2026: khách quá nhịp lấy mực để kinh doanh gọi hỏi thăm.
        {'label': 'Khách lâu chưa gọi mực', 'href': '/khach-hang/nhac-muc', 'prefixes': ('/khach-hang/nhac-muc',), 'roles': ('sales', 'finance')},
        # Zalo OA + ZNS (TUẤN 11/12/2026): kinh doanh lập đợt tin, giám đốc duyệt; cài đặt OA chỉ giám đốc.
        {'label': 'Tin ZNS khách', 'href': '/zalo-oa/dot', 'prefixes': ('/zalo-oa/dot',), 'roles': ('sales', 'director')},
        {'label': 'Zalo OA', 'href': '/zalo-oa', 'prefixes': ('/zalo-oa',), 'roles': ('director',), 'hidden': True, 'highlight': '/zalo-oa/dot'},
        # Khách gửi form trên website (TUẤN 30/12/2026): app tự đọc, giao kinh doanh trả lời; giám đốc xem cả đội và nối web.
        {'label': 'Khách web', 'href': '/khach-web', 'prefixes': ('/khach-web',), 'roles': ('sales', 'director')},
        # Việc ONE giao (TUẤN 29/12/2026): việc giám đốc duyệt bên ONE, tách khỏi phần app tự làm; công tắc nhận và trần riêng.
        {'label': 'Việc ONE giao', 'href': '/viec-one-giao', 'prefixes': ('/viec-one-giao',), 'roles': ('director',)},
        {'label': 'Đơn nháp từ Zalo', 'href': '/don-nhap-zalo', 'prefixes': ('/don-nhap-zalo',), 'roles': ('sales',), 'hidden': True, 'highlight': '/hop-zalo'},
        # Trợ lý Zalo đợt 4 (TUẤN duyệt mẫu 06/11/2026): tin soạn sẵn gửi khách (nhắc nợ, báo giá, hỏi thăm sau sửa).
        {'label': 'Tin gửi khách', 'href': '/tin-gui-khach', 'prefixes': ('/tin-gui-khach',), 'roles': ('sales', 'finance', 'dispatcher'), 'hidden': True, 'highlight': '/hop-zalo'},
        # Đội AI (TUẤN duyệt 15/11/2026): Trưởng nhóm AI đọc tin Zalo khách, giao hỏi giá / công nợ / tin chưa rõ khách.
        {'label': 'Tin Zalo cần trả lời', 'href': '/tin-zalo', 'prefixes': ('/tin-zalo',), 'roles': ('sales', 'finance', 'dispatcher'), 'hidden': True, 'highlight': '/hop-zalo'},
        # TUẤN 01/11/2026: Đăng web vào nhóm Bán hàng, Kinh doanh dùng được (bật tự soạn vẫn chỉ Giám đốc).
        {'label': 'Đăng web', 'href': '/dang-web', 'prefixes': ('/dang-web',), 'roles': ('sales',)},
        # Menu gọn 17/11/2026: bỏ nhóm Báo cáo, mỗi báo cáo về nhóm nghiệp vụ của nó.
        {'label': 'Báo cáo bán hàng', 'href': '/bao-cao/ban-hang', 'prefixes': ('/bao-cao/ban-hang',), 'roles': ('sales', 'finance')},
    )},
    {'label': 'Dịch vụ', 'section': 'Nghiệp vụ', 'items': (
        {'label': 'Phiếu dịch vụ', 'href': '/dich-vu', 'prefixes': ('/dich-vu',), 'roles': ('dispatcher', 'reception', 'technician')},
        {'label': 'Điều phối', 'href': '/dieu-phoi', 'prefixes': ('/dieu-phoi',), 'roles': ('dispatcher',)},
        # Bảng xưởng (TUẤN duyệt mẫu 17/11/2026) thay "Máy chờ kiểm tra": mọi máy ở xưởng, việc cần làm + ai làm.
        {'label': 'Bảng xưởng', 'href': '/kiem-tra-may', 'prefixes': ('/kiem-tra-may',), 'roles': ('technician', 'dispatcher', 'sales')},
        {'label': 'Giao thợ trả cả chuyến', 'href': '/tra-may-ca-chuyen', 'prefixes': ('/tra-may-ca-chuyen',), 'roles': ('dispatcher',), 'hidden': True, 'highlight': '/kiem-tra-may'},
        # TUẤN 06/11/2026: kinh doanh (Thanh) được tự nhận đơn Mực định kỳ khi khách gọi; chỉ màn nhận đơn, không vào phiếu dịch vụ.
        {'label': 'Nhận đơn dịch vụ', 'href': '/dich-vu/moi', 'prefixes': ('/dich-vu/moi', '/dich-vu/chon-khach', '/dich-vu/tim-khach'), 'roles': ('dispatcher', 'reception', 'technician', 'sales'), 'hidden': True, 'highlight': '/dich-vu'},
        # F2: bản xem chỉ đọc phiếu dịch vụ cho kế toán (đối chiếu báo thu) và kho (linh kiện, máy đang giữ); không giá vốn, không thao tác.
        {'label': 'Xem phiếu dịch vụ', 'href': '/xem-dich-vu', 'prefixes': ('/xem-dich-vu',), 'roles': ('finance', 'warehouse'), 'hidden': True},
        # TUẤN 26/10: khách mang máy tới cửa hàng; kinh doanh (Thanh) nhận, trả máy và thu tiền tại quầy.
        {'label': 'Máy khách tại quầy', 'href': '/quay-sua', 'prefixes': ('/quay-sua',), 'roles': ('dispatcher', 'sales')},
        # Báo giá nhanh (TUẤN duyệt mẫu B1 14/11/2026): khách hỏi giá sửa khi chưa gửi máy.
        {'label': 'Hỏi giá sửa', 'href': '/hoi-gia', 'prefixes': ('/hoi-gia',), 'roles': ('dispatcher', 'reception', 'sales'), 'hidden': True, 'highlight': '/cac-bao-gia'},
        # Báo giá hợp đồng sửa chữa (TUẤN duyệt mẫu H1–H3 14/11/2026): báo giá trước nhiều model để khách ký hợp đồng.
        {'label': 'Báo giá hợp đồng', 'href': '/bao-gia-hop-dong', 'prefixes': ('/bao-gia-hop-dong',), 'roles': ('dispatcher',), 'hidden': True, 'highlight': '/cac-bao-gia'},
        # Báo giá sửa đã lập (TUẤN 16/11/2026): xem lại báo giá cũ, tab Một máy / Gộp nhiều máy (báo giá gộp mẫu duyệt 15/11).
        {'label': 'Báo giá sửa máy', 'href': '/bao-gia-sua', 'prefixes': ('/bao-gia-sua', '/bao-gia-gop'), 'roles': ('dispatcher',), 'hidden': True, 'highlight': '/cac-bao-gia'},
        # Trợ lý Zalo đợt 2 (TUẤN 06/11/2026): phiếu nháp bot ghi từ tin Zalo, điều phối duyệt Tạo phiếu / Bỏ nháp.
        {'label': 'Phiếu nháp từ Zalo', 'href': '/phieu-nhap-zalo', 'prefixes': ('/phieu-nhap-zalo',), 'roles': ('dispatcher',), 'hidden': True, 'highlight': '/hop-zalo'},
        {'label': 'Máy đang giữ', 'href': '/may-dang-giu', 'prefixes': ('/may-dang-giu',), 'roles': ('dispatcher','warehouse')},
        {'label': 'Thiết bị của khách', 'href': '/thiet-bi', 'prefixes': ('/thiet-bi',), 'roles': ('dispatcher', 'reception', 'technician', 'sales')},
        # Care (TUẤN duyệt 19/11/2026): hai trang mới, hiện trên menu care.quanlythanhduc.com; tên miền chính mở bằng link.
        {'label': 'Máy đã bán', 'href': '/may-da-ban', 'prefixes': ('/may-da-ban',), 'roles': ('dispatcher', 'reception', 'technician', 'sales'), 'hidden': True, 'highlight': '/thiet-bi'},
        {'label': 'Bảo hành sửa chữa', 'href': '/bao-hanh-sua-chua', 'prefixes': ('/bao-hanh-sua-chua',), 'roles': ('dispatcher', 'reception', 'technician', 'sales'), 'hidden': True, 'highlight': '/dich-vu'},
    )},
    {'label': 'Kho', 'section': 'Nghiệp vụ', 'items': (
        {'label': 'Tồn kho', 'href': '/ton-kho', 'prefixes': ('/ton-kho', '/the-kho'), 'roles': ('sales', 'warehouse', 'finance')},
        # TUẤN 28/10: bỏ khỏi menu; trang vẫn mở từ Việc của tôi/Tổng quan, giữ mục để chặn quyền (chỉ thủ kho).
        {'label': 'Hàng sắp hết', 'href': '/ton-kho?canh-bao=1', 'prefixes': ('/ton-kho',), 'roles': ('warehouse',), 'query': {'canh-bao': True}, 'hidden': True, 'highlight': '/ton-kho'},
        {'label': 'Phiếu nhập xuất kho', 'href': '/phieu-kho', 'prefixes': ('/phieu-kho',), 'roles': ('warehouse', 'finance')},
        # SX1: TUẤN 26/10 muốn Sản xuất nằm trong nhóm Kho (hàng làm xong nhập kho), không đứng riêng.
        {'label': 'Sản xuất', 'href': '/san-xuat', 'prefixes': ('/san-xuat',), 'roles': ('technician','dispatcher','warehouse')},
        # Báo cáo sản xuất tuần (TUẤN duyệt 06/11/2026): có giá vốn nên không cho thợ, điều phối; mở từ nút ở trang Sản xuất.
        # Định mức vật tư (TUẤN duyệt 06/11/2026): sửa định mức là thủ kho, điều phối; thợ không mở; mở từ nút ở trang Sản xuất.
        {'label': 'Định mức vật tư', 'href': '/san-xuat/dinh-muc', 'prefixes': ('/san-xuat/dinh-muc',), 'roles': ('warehouse','dispatcher'), 'hidden': True, 'highlight': '/san-xuat'},
        {'label': 'Báo cáo sản xuất', 'href': '/san-xuat/bao-cao', 'prefixes': ('/san-xuat/bao-cao',), 'roles': ('warehouse','finance'), 'hidden': True, 'highlight': '/san-xuat'},
        {'label': 'Yêu cầu linh kiện', 'href': '/yeu-cau-linh-kien', 'prefixes': ('/yeu-cau-linh-kien',), 'roles': ('warehouse',)},
        {'label':'Hàng chờ xử lý','href':'/cho-xu-ly','prefixes':('/cho-xu-ly',),'roles':('warehouse','finance','dispatcher')},
        # Menu gọn 17/11/2026: báo cáo hàng chờ xử lý mở bằng nút trên trang Hàng chờ xử lý.
        {'label': 'Báo cáo hàng chờ xử lý', 'href': '/bao-cao/cho-xu-ly', 'prefixes': ('/bao-cao/cho-xu-ly',), 'roles': ('finance',), 'hidden': True, 'highlight': '/cho-xu-ly'},
        {'label': 'Linh kiện thu hồi', 'href': '/linh-kien-thu-hoi', 'prefixes': ('/linh-kien-thu-hoi',), 'roles': ('technician','warehouse','dispatcher','finance')},
        {'label': 'Hàng hóa', 'href': '/hang-hoa', 'prefixes': ('/hang-hoa',), 'roles': ('sales', 'warehouse', 'finance')},
    )},
    {'label': 'Mua hàng', 'section': 'Nghiệp vụ', 'items': (
        {'label': 'Đơn mua', 'href': '/don-mua', 'prefixes': ('/don-mua',), 'roles': ('warehouse', 'finance')},
        {'label': 'Nhà cung cấp', 'href': '/nha-cung-cap', 'prefixes': ('/nha-cung-cap',), 'roles': ('warehouse', 'finance')},
        {'label': 'Báo cáo mua hàng', 'href': '/bao-cao-mua-hang', 'prefixes': ('/bao-cao-mua-hang',), 'roles': ('warehouse', 'finance')},
    )},
    {'label': 'Tài chính', 'section': 'Nghiệp vụ', 'items': (
        {'label': 'Báo thu', 'href': '/bao-thu', 'prefixes': ('/bao-thu', '/hoan-tien', '/dich-vu/can-thu'), 'roles': ('finance',)},
        # Nhắc xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026): thợ tích khi hoàn thành, kế toán đánh dấu đã xuất.
        {'label': 'Cần xuất hóa đơn', 'href': '/hoa-don-can-xuat', 'prefixes': ('/hoa-don-can-xuat',), 'roles': ('finance',)},
        {'label': 'Thu chi · Sổ quỹ', 'href': '/thu-chi', 'prefixes': ('/thu-chi', '/so-quy'), 'roles': ('finance',)},
        {'label': 'Công nợ khách hàng', 'href': '/cong-no-khach-hang', 'prefixes': ('/cong-no-khach-hang',), 'roles': ('finance',)},
        {'label': 'Công nợ nhà cung cấp', 'href': '/cong-no-ncc', 'prefixes': ('/cong-no-ncc',), 'roles': ('finance',)},
        {'label': 'Chi phí phát sinh', 'href': '/chi-phi-tho', 'prefixes': ('/chi-phi-tho',), 'roles': ('finance',)},
        {'label': 'Điều chỉnh sổ', 'href': '/dieu-chinh', 'prefixes': ('/dieu-chinh',), 'roles': ('finance',)},
        {'label': 'Chốt sổ', 'href': '/chot-so', 'prefixes': ('/chot-so',), 'roles': ('finance',)},
        {'label': 'Báo cáo tài chính', 'href': '/bao-cao/tai-chinh', 'prefixes': ('/bao-cao/tai-chinh',), 'roles': ('finance',)},
        {'label': 'Lãi ròng', 'href': '/bao-cao/lai-rong', 'prefixes': ('/bao-cao/lai-rong',), 'roles': ('director',)},
    )},
    {'label': 'Danh mục', 'section': 'Quản lý & thiết lập', 'items': (
        {'label': 'Nhóm hàng', 'href': '/nhom-hang', 'prefixes': ('/nhom-hang',), 'roles': ('warehouse',)},
        {'label': 'Danh sách kho', 'href': '/kho', 'prefixes': ('/kho',), 'roles': ('warehouse',)},
        # Menu gọn 17/11/2026: dùng một lần, mở từ trang Danh sách kho.
        {'label': 'Tồn đầu kỳ', 'href': '/ton-dau-ky', 'prefixes': ('/ton-dau-ky',), 'roles': ('warehouse',), 'hidden': True, 'highlight': '/kho'},
        {'label': 'Thiết lập tài chính', 'href': '/ghep-tai-chinh', 'prefixes': ('/quy', '/danh-muc-thu-chi', '/ghep-tai-chinh', '/thue-vat'), 'roles': ('finance',)},
    )},
)
# Tài khoản có phạm vi riêng: quyền giám đốc ở menu nghiệp vụ không bao gồm quản trị.
ACCOUNT_GROUPS = (
    # Xếp theo vòng tháng: duyệt công → bảng công → KPI → hoa hồng → lương → chi lương.
    {'label': 'Nhân sự & lương', 'section': 'Quản lý & thiết lập', 'items': (
        {'label': 'Duyệt chấm công', 'href': '/cham-cong/duyet', 'prefixes': ('/cham-cong/duyet',), 'roles': ('director','finance')},
        {'label': 'Bảng công', 'href': '/cham-cong/bang', 'prefixes': ('/cham-cong/bang',), 'roles': ('finance',)},
        {'label': 'KPI tổng', 'href': '/kpi/tong', 'prefixes': ('/kpi/tong',), 'roles': ('director',)},
        {'label': 'Hoa hồng tháng', 'href': '/hoa-hong/thang', 'prefixes': ('/hoa-hong/thang',), 'roles': ('finance',)},
        {'label': 'Bảng lương', 'href': '/luong', 'prefixes': ('/luong',), 'roles': ('director',), 'payroll_page': True},
        {'label': 'Chi lương', 'href': '/luong/chi', 'prefixes': ('/luong/chi',), 'roles': ('finance',), 'payroll_page': True},
    )},
    {'label': 'Quản trị', 'section': 'Quản lý & thiết lập', 'items': (
        {'label': 'Hồ sơ nhân viên', 'href': '/nhan-su', 'prefixes': ('/nhan-su',), 'roles': ('admin','director')},
        {'label': 'Mục tiêu KPI', 'href': '/kpi/muc-tieu', 'prefixes': ('/kpi/muc-tieu',), 'roles': ('director',)},
        {'label': 'Quy tắc hoa hồng', 'href': '/hoa-hong/quy-tac', 'prefixes': ('/hoa-hong/quy-tac',), 'roles': ('director',)},
        {'label': 'Ngày lễ', 'href': '/cham-cong/ngay-le', 'prefixes': ('/cham-cong/ngay-le',), 'roles': ('director',)},
        {'label': 'Tài khoản nhân viên', 'href': '/tai-khoan', 'prefixes': ('/tai-khoan',), 'roles': ('admin',)},
        {'label': 'Hạn mức duyệt', 'href': '/han-muc-duyet', 'prefixes': ('/han-muc-duyet',), 'roles': ('director',)},
        # Tủ hồ sơ công ty (TUẤN duyệt thiết kế 29/12/2026): mọi vai vào được, quyền từng tủ/hồ sơ ở app/company_docs.py.
        # Menu nằm ở quantri (nhóm Hồ sơ, app/web/sites.py); trang chính chỉ có lối tắt tủ 09 ở Cá nhân (PERSONAL).
        {'label': 'Tủ hồ sơ', 'href': '/ho-so-cong-ty', 'prefixes': ('/ho-so-cong-ty',),
         'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director','admin'), 'hidden': True},
        # C2 Sổ quy tắc (TUẤN duyệt mẫu 09/12/2026): giám đốc xem mọi luật đang chạy; nhân viên xem Quy tắc của tôi.
        {'label': 'Sổ quy tắc', 'href': '/so-quy-tac', 'prefixes': ('/so-quy-tac',), 'roles': ('director',)},
        {'label': 'Đội AI', 'href': '/doi-ai', 'prefixes': ('/doi-ai',), 'roles': ('director',)},
        # Đợt 2 rà soát (TUẤN duyệt 16/11/2026): 4 trang AI/Zalo thành tab của Đội AI (app/web/hubs.py), đường dẫn cũ giữ nguyên.
        {'label': 'Nhân viên AI', 'href': '/nhan-vien-ao', 'prefixes': ('/nhan-vien-ao',), 'roles': ('director',), 'hidden': True, 'highlight': '/doi-ai'},
        {'label': 'Trợ lý AI', 'href': '/tro-ly-ai', 'prefixes': ('/tro-ly-ai',), 'roles': ('director',), 'hidden': True, 'highlight': '/doi-ai'},
        {'label': 'Tin nhắn Zalo', 'href': '/zalo/tin-nhan', 'prefixes': ('/zalo/tin-nhan', '/zalo/bao-cao-sang', '/zalo/nhac-no'), 'roles': ('director',), 'hidden': True, 'highlight': '/doi-ai'},
        {'label': 'Trợ lý Zalo', 'href': '/zalo/tro-ly', 'prefixes': ('/zalo/tro-ly',), 'roles': ('director',), 'hidden': True, 'highlight': '/doi-ai'},
        {'label': 'Tốc độ app', 'href': '/toc-do', 'prefixes': ('/toc-do',), 'roles': ('director','admin')},
        {'label': 'Quy chuẩn giao diện', 'href': '/ui/quy-chuan', 'prefixes': ('/ui/quy-chuan',), 'roles': ('director',)},
        {'label': 'Phiếu lương', 'href': '/phieu-luong', 'prefixes': ('/phieu-luong',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director'), 'account_page': True, 'payroll_page': True},
        {'label': 'Tạm ứng', 'href': '/tam-ung', 'prefixes': ('/tam-ung',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director'), 'account_page': True, 'payroll_page': True},
        {'label': 'Cá nhân', 'href': '/ca-nhan', 'prefixes': ('/ca-nhan',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director','admin'), 'account_page': True},
        {'label': 'Quy tắc của tôi', 'href': '/quy-tac-cua-toi', 'prefixes': ('/quy-tac-cua-toi',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director'), 'account_page': True},
        {'label': 'Hồ sơ của tôi', 'href': '/ho-so-cua-toi', 'prefixes': ('/ho-so-cua-toi',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director','admin'), 'account_page': True},
        {'label': 'Đổi mật khẩu', 'href': '/doi-mat-khau', 'prefixes': ('/doi-mat-khau',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director','admin'), 'account_page': True},
    )},
    # Menu gọn 17/11/2026: việc riêng của mỗi người gom cuối menu.
    {'label': 'Cá nhân', 'section': 'Quản lý & thiết lập', 'items': (
        {'label': 'Chấm công', 'href': '/cham-cong', 'prefixes': ('/cham-cong',), 'roles': ('sales','reception','dispatcher','warehouse','technician','finance','director','admin')},
        {'label': 'Tiền tôi giữ', 'href': '/tien-toi-giu', 'prefixes': ('/tien-toi-giu',),
         'roles': ('technician','dispatcher','reception','sales','warehouse','finance','director','admin'), 'menu_roles': ('technician',)},
        {'label': 'Hàng tôi giữ', 'href': '/hang-toi-giu', 'prefixes': ('/hang-toi-giu',), 'roles': ('technician','warehouse'), 'menu_roles': ('technician',)},
        {'label': 'KPI của tôi', 'href': '/kpi', 'prefixes': ('/kpi',), 'roles': ('technician','sales','dispatcher','warehouse','finance')},
        {'label': 'Hoa hồng của tôi', 'href': '/hoa-hong', 'prefixes': ('/hoa-hong',), 'roles': ('sales','technician')},
    )},
)
_BOOL_QUERY = TypeAdapter(bool)
PUBLIC_PATHS = frozenset(('/', '/dang-nhap', '/dang-xuat'))
ROLE_LABELS = {'director': 'Giám đốc', 'finance': 'Kế toán', 'dispatcher': 'Điều phối',
               'reception': 'Lễ tân', 'technician': 'Kỹ thuật', 'sales': 'Kinh doanh',
               'warehouse': 'Thủ kho', 'admin': 'Quản trị'}
HOME_PAGES = (('finance', '/tong-quan'), ('dispatcher', '/dieu-phoi'), ('reception', '/dich-vu'),
              ('technician', '/viec-cua-toi'), ('sales', '/viec-cua-toi'), ('warehouse', '/viec-cua-toi'),
              ('admin', '/tai-khoan'))  # F3: tài khoản chỉ có vai Quản trị không vào Việc của tôi (403)


def items():
    return tuple(item for group in GROUPS for item in group['items'])


def matching(path, query=None):
    """Đường dẫn cụ thể thắng prefix cha, không dùng phép hợp quyền của cha."""
    query = query or {}
    matches = []
    for item in items() + tuple(item for group in ACCOUNT_GROUPS for item in group['items']):
        for prefix in item['prefixes']:
            base = prefix
            if not (path == base or path.startswith(base + '/') or path == base + '.csv'):
                continue
            conditions = tuple(item.get('query', {}).items())
            def same(key, expected):
                value = str(query.get(key, ''))
                if expected is True:
                    # Dùng đúng parser của FastAPI, gồm cả t/y và chữ hoa.
                    try:
                        return _BOOL_QUERY.validate_python(value)
                    except ValidationError:
                        return False
                return value == expected
            if all(same(key, expected) for key, expected in conditions):
                matches.append(((len(base), len(conditions)), item))
    return max(matches, key=lambda pair: pair[0])[1] if matches else None


# Khuôn 8: trang Cá nhân và menu tài khoản màn thợ dùng chung danh sách việc riêng của mỗi người.
PERSONAL = (('/cham-cong','Chấm công','Vào ca, ra ca, xin nghỉ hoặc bổ sung công.'),
            ('/phieu-luong','Phiếu lương','Lương từng tháng đã duyệt.'),
            ('/tam-ung','Tạm ứng','Xin tạm ứng và xem khoản đã chi.'),
            ('/kpi','KPI của tôi','Chỉ số tháng này, tạm tính.'),
            ('/hoa-hong','Hoa hồng của tôi','Hoa hồng theo quy tắc của vị trí.'),
            ('/quy-tac-cua-toi','Quy tắc của tôi','Luật đang áp dụng cho công việc của bạn.'),
            ('/ho-so-cong-ty/09','Thông báo – Biểu mẫu','Quy định, thông báo và biểu mẫu chung của công ty.'))


def allowed(user, path, query=None):
    item = matching(path, query)
    if item and item.get('payroll_page') and 'admin' in user.roles and 'director' not in user.roles:return False
    return item is not None and (not item.get('technician_page') or 'technician' in user.roles) and has_role(user, *item['roles'])


_TICKET_PATH = re.compile(r'^/dich-vu/(\d+)$')


def visible_link(user, link):
    """Link cảnh báo/nguồn chỉ giữ khi người xem mở được; link phiếu dịch vụ đổi sang bản xem theo quyền; không thì None (R2)."""
    if not link:
        return None
    target = link.split('#')[0].split('?')[0]
    if allowed(user, target):
        return link
    m = _TICKET_PATH.match(target)
    return ticket_url(user, int(m.group(1))) if m else None


def ticket_url(user, ticket_id, anchor=''):
    """F2: link phiếu dịch vụ mở được theo vai: trang đầy đủ, bản xem chỉ đọc, hoặc None (hiện chữ)."""
    if allowed(user, '/dich-vu'): return f'/dich-vu/{ticket_id}{anchor}'
    if allowed(user, '/xem-dich-vu'): return f'/xem-dich-vu/{ticket_id}'
    return None


def check_access(user, path, query=None):
    if not allowed(user, path, query):
        raise BusinessError('FORBIDDEN', 'Bạn không có quyền vào trang này', status=403)


def pure_technician(user):
    return set(user.roles)=={'technician'}


def home_url(user):
    if pure_technician(user): return '/tho'
    return next((href for role, href in HOME_PAGES if has_role(user, role)), '/viec-cua-toi')


def work_url(user):
    """Đích danh sách theo vai trò cho nơi còn dùng helper; mặc định an toàn."""
    return next((href for role, href in (('technician', '/dich-vu'), ('sales', '/don-ban'),
                                       ('warehouse', '/phieu-kho')) if has_role(user, role)), '/viec-cua-toi')


_ICON = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>'
# Biểu tượng tab dưới của màn thợ (SVG nét, không emoji).
TAB_ICONS = {
    '/tho': _ICON.format('<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"></path>'),
    '/hang-toi-giu': _ICON.format('<path d="M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10"></path>'),
    '/tien-toi-giu': _ICON.format('<path d="M3 7h18v12H3zM3 11h18M16 15h2"></path>'),
    '/thiet-bi': _ICON.format('<rect x="5" y="3" width="14" height="7" rx="1"></rect><path d="M3 10h18v8h-3M6 18H3v-8M7 14h10v7H7z"></path>'),
    '/tra-gia': _ICON.format('<path d="M20.6 13.4l-7.2 7.2a2 2 0 01-2.8 0L3 13V3h10l7.6 7.6a2 2 0 010 2.8zM7.5 7.5h.01"></path>'),
}


_NAV_ICON = '<svg class="nav-ico" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{}"></path></svg>'
# Biểu tượng thanh menu bên trái: theo nhóm, và theo trang cho nhóm "Của tôi".
NAV_ICONS = {k: _NAV_ICON.format(v) for k, v in {
    'Bán hàng': 'M3 4h2l2.4 11h11l2-8H6.2M10 20h.01M17 20h.01',
    'Dịch vụ': 'M14.7 6.3a4 4 0 00-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 005.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z',
    'Kho': 'M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10',
    'Mua hàng': 'M6 2l-3 4v14h18V6l-3-4zM3 6h18M16 10a4 4 0 01-8 0',
    'Tài chính': 'M3 6h18v12H3zM3 10h18M7 15h3',
    'Cá nhân': 'M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2M12 11a4 4 0 100-8 4 4 0 000 8z',
    'Danh mục': 'M4 5h16v14H4zM8 9h8M8 13h8M8 17h5',
    'Khách hàng': 'M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8z',
    'Nhân sự & lương': 'M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM23 21v-2a4 4 0 00-3-3.9M16 3.1a4 4 0 010 7.8',
    'Quản trị': 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4',
    '/viec-cua-toi': 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
    '/tong-quan': 'M3 12l9-8 9 8M5 10v10h14V10',
    '/cac-bao-gia': 'M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h7',
    '/khach-hang': 'M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8z',
    '/cho-anh-duyet': 'M9 11l3 3 8-8M20 12v7a2 2 0 01-2 2H6a2 2 0 01-2-2V5a2 2 0 012-2h9',
    '/hop-zalo': 'M21 12a8 8 0 01-11.5 7.2L4 21l1.8-5.5A8 8 0 1121 12zM8 12h.01M12 12h.01M16 12h.01',
    '/cham-cong': 'M12 3a9 9 0 100 18 9 9 0 000-18zM12 7v5l3 2',
    '/kpi': 'M4 20V10M10 20V4M16 20v-7',
    '/hoa-hong': 'M12 2v20M17 6H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6',
    '/tho': 'M3 5h18v15H3zM3 10h18M8 3v4M16 3v4',
    # Menu Care (care.quanlythanhduc.com, TUẤN duyệt 19/11/2026).
    '/dich-vu': 'M14.7 6.3a4 4 0 00-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 005.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z',
    '/kiem-tra-may': 'M3 21h18M5 21V9l7-5 7 5v12M9 21v-6h6v6',
    '/thiet-bi': 'M6 9V3h12v6M6 18H4a2 2 0 01-2-2v-5a2 2 0 012-2h16a2 2 0 012 2v5a2 2 0 01-2 2h-2M6 14h12v7H6z',
    '/may-da-ban': 'M20 7l-8-4-8 4 8 4 8-4zM4 7v10l8 4 8-4V7M12 11v10',
    '/bao-hanh-sua-chua': 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4',
    '/bang-gia': 'M20.6 13.4L13.4 20.6a2 2 0 01-2.8 0L3 13V3h10l7.6 7.6a2 2 0 010 2.8zM7.5 7.5h.01',
    # Menu Quản trị (quantri.quanlythanhduc.com, TUẤN duyệt 19/11/2026).
    'Báo cáo': 'M4 20V10M10 20V4M16 20v-7M2 20h20',
    '/so-lieu': 'M3 3v18h18M7 15l4-4 3 3 5-6',
    '/bao-cao/lai-rong': 'M12 2v20M17 6H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6',
    'Thiết lập': 'M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6',
    'Hệ thống': 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4',
    'Hồ sơ': 'M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2z',
    '/ho-so-cong-ty': 'M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2z',
    '/dang-web': 'M12 2a10 10 0 100 20 10 10 0 000-20zM2 12h20M12 2a15 15 0 010 20M12 2a15 15 0 000 20',
    # Menu Zalo (zalo.quanlythanhduc.com, TUẤN duyệt 19/11/2026).
    '/zalo/hop-thu': 'M21 12a8 8 0 01-11.5 7.2L4 21l1.8-5.5A8 8 0 1121 12z',
    '/tin-zalo': 'M12 8v4M12 16h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z',
    '/tin-gui-khach': 'M22 2L11 13M22 2l-7 20-4-9-9-4z',
    '/don-nhap-zalo': 'M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h5',
    '/phieu-nhap-zalo': 'M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h5',
    '/zalo/tu-tra-loi': 'M13 2L3 14h9l-1 8 10-12h-9z',
    '/zalo/bao-cao-sang': 'M4 4h16v12H5.2L4 17.2zM8 8h8M8 12h5',
    '/zalo-oa/tu-gui': 'M22 2L11 13M22 2l-7 20-4-9-9-4z',
    '/zalo-oa/dot': 'M4 6h16M4 12h16M4 18h10',
    '/khach-web': 'M3 5h18v14H3zM3 9h18M7 13h6M7 16h4',
    '/viec-one-giao': 'M9 11l3 3 8-8M20 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V6a2 2 0 012-2h9',
    '/zalo-oa/nhat-ky': 'M12 8v4l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0z',
    '/zalo-oa': 'M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1',
}.items()}
# Menu gọn (TUẤN duyệt mẫu 17/11/2026): thứ tự nhóm nghiệp vụ theo việc chính của người dùng (vai ghi trên tài khoản),
# nhóm của việc chính lên trước; giám đốc giữ thứ tự gốc. Chỉ đổi chỗ hiện, không đổi quyền.
GROUP_ORDER = (('sales', ('Bán hàng', 'Tài chính', 'Dịch vụ', 'Kho', 'Mua hàng')),
               ('finance', ('Tài chính', 'Bán hàng', 'Kho', 'Mua hàng', 'Dịch vụ')),
               ('dispatcher', ('Dịch vụ', 'Kho', 'Bán hàng', 'Mua hàng', 'Tài chính')),
               ('warehouse', ('Kho', 'Mua hàng', 'Dịch vụ', 'Bán hàng', 'Tài chính')))


# Menu gọn 17/11/2026: 3 tab dưới điện thoại theo việc chính (vai ghi trên tài khoản, vai đầu khớp thắng);
# thiếu quyền mục nào thì lấp bằng PHONE_TABS. Ô thứ tư là Menu.
ROLE_TABS = (('director', (('/cho-anh-duyet', 'Duyệt'), ('/tong-quan', 'Tổng quan'), ('/dieu-phoi', 'Điều phối'))),
             ('sales', (('/viec-cua-toi', 'Việc'), ('/don-ban', 'Đơn bán'), ('/bao-thu', 'Báo thu'))),
             ('finance', (('/viec-cua-toi', 'Việc'), ('/bao-thu', 'Báo thu'), ('/thu-chi', 'Thu chi'))))
# Thanh dưới trên điện thoại: tối đa 3 lối tắt theo thứ tự này, ô thứ tư là Menu.
PHONE_TABS = (('/viec-cua-toi', 'Việc'), ('/tong-quan', 'Tổng quan'), ('/dieu-phoi', 'Điều phối'), ('/dich-vu', 'Dịch vụ'),
              ('/don-ban', 'Đơn bán'), ('/ton-kho', 'Tồn kho'), ('/bao-thu', 'Báo thu'), ('/cham-cong', 'Chấm công'))


# TUẤN 14/11/2026: thêm Bảng giá (tra giá gói sửa theo model) vào menu màn thợ.
TECH_LINKS = (('/tho','Hôm nay'),('/hang-toi-giu','Hàng tôi giữ'),('/tien-toi-giu','Tiền tôi giữ'),('/thiet-bi','Thiết bị'),('/tra-gia','Bảng giá'))
TECH_PATHS = ('/tho', '/hang-toi-giu', '/tien-toi-giu')


def technician_shell(user, path, query=None):
    """Khung màn thợ: thợ thuần luôn dùng; người vừa là thợ vừa vai khác dùng khi đang ở trang của thợ."""
    if pure_technician(user): return True
    if 'technician' not in user.roles: return False
    if any(path == p or path.startswith(p + '/') for p in TECH_PATHS): return True
    return (path.startswith('/giao-don/') or path.startswith('/tho-tra-hang')) and (query or {}).get('return_to') == 'tho'


# Gọn trang chính (TUẤN duyệt mẫu 19/11/2026): tên miền chính chỉ còn vận hành hằng ngày. Các mục này hiện trên
# menu zalo.*, care.*, quantri.* (app/web/sites.py); trang vẫn mở được trên tên miền chính bằng link cũ, quyền giữ nguyên.
MAIN_HIDDEN = frozenset(('/hop-zalo', '/thiet-bi', '/dang-web', '/bao-cao/ban-hang', '/bao-cao-mua-hang',
                         '/bao-cao/tai-chinh', '/bao-cao/lai-rong', '/dieu-chinh', '/nhom-hang', '/kho', '/ghep-tai-chinh',
                         '/cham-cong/duyet', '/cham-cong/bang', '/kpi/tong', '/hoa-hong/thang', '/luong', '/luong/chi',
                         '/nhan-su', '/kpi/muc-tieu', '/hoa-hong/quy-tac', '/cham-cong/ngay-le', '/tai-khoan',
                         '/han-muc-duyet', '/so-quy-tac', '/doi-ai', '/toc-do', '/ui/quy-chuan'))


# Việc riêng của thợ và con số của chính mình: giám đốc xem ở trang tổng, không cần trên menu.
# TUẤN 19/11/2026: giám đốc bỏ cả Chấm công khỏi menu (vẫn mở từ Cá nhân ở nút tài khoản).
DIRECTOR_HIDDEN = ('/kpi', '/hoa-hong', '/tien-toi-giu', '/hang-toi-giu', '/cham-cong')


def site_menu(user, path, query, site):
    """Menu tên miền con (care.*, zalo.*, quantri.*): chỉ các mục của site, vẫn lọc theo quyền; khung máy tính cho cả thợ."""
    from . import sites
    current = matching(path, query)
    base = lambda h: h.split('?')[0]
    groups = [dict(label=label, section='', active=False, icon=NAV_ICONS.get(label, ''),
                   items=[dict(href=h, label=l, active=bool(current) and current is matching(base(h)), icon=NAV_ICONS.get(base(h), '')) for h, l in links])
              for label, links in sites.menu_groups(user, site)]
    picked = [i for g in groups for i in g['items']]
    # Nhiều mục cùng một mục nav (vd. /zalo-oa/tu-gui và /zalo-oa/nhat-ky đều thuộc 'Zalo OA'): chỉ sáng mục khớp đường dẫn dài nhất.
    if sum(i['active'] for i in picked) > 1:
        under = [i for i in picked if path == base(i['href']) or path.startswith(base(i['href']) + '/')]
        best = max((len(base(i['href'])) for i in under), default=0)
        winners = [i for i in under if len(base(i['href'])) == best]
        if len(winners) == 1:
            for i in picked:
                i['active'] = i is winners[0]
    # Trang ẩn (vd. Nhận đơn) sáng mục cha của nó; còn không thì theo đường dẫn cha (vd. /dich-vu/12).
    for test in ((lambda i: bool(current) and current.get('highlight') == base(i['href'])),
                 (lambda i: path == base(i['href']) or path.startswith(base(i['href']) + '/'))):
        if any(i['active'] for i in picked):
            break
        for i in picked:
            if test(i):
                i['active'] = True
                break
    for g in groups:
        g['active'] = any(i['active'] for i in g['items'])
    tabs = [dict(href=i['href'], label=i['label'], icon=i['icon'], active=i['active']) for i in picked][:3]
    roles = ', '.join(label for role, label in ROLE_LABELS.items() if role in user.roles)
    return dict(groups=groups, tabs=tabs, crumb=None, roles=roles, technician=False, pure=pure_technician(user),
                home=sites.home_url(user, site) or home_url(user), personal=[], site=site)


def menu(user, path, query=None, site=None):
    if site:
        return site_menu(user, path, query, site)
    current = matching(path, query)
    groups = []
    shell = technician_shell(user, path, query)
    if shell:
        groups = [dict(label='', section='', items=[dict(href=href,label=label,active=(current is matching(href.split('?')[0]))) for href,label in TECH_LINKS], active=False)]
    for group in GROUPS + ACCOUNT_GROUPS:
        visible = [dict(item, active=item is current or (bool(current) and not item.get('highlight') and current.get('highlight')==item['href'])) for item in group['items'] if not item.get('hidden') and item['href'] not in MAIN_HIDDEN and not pure_technician(user) and (not item.get('technician_page') or 'technician' in user.roles) and not item.get('account_page') and not (item.get('payroll_page') and 'admin' in user.roles and 'director' not in user.roles) and not (item['href'] in DIRECTOR_HIDDEN and 'director' in user.roles) and has_role(user, *item.get('menu_roles',item['roles']))]
        if visible:
            if len(visible) == 1 and visible[0].get('solo'): visible[0]['label'] = visible[0]['solo']  # Mục lẻ đứng riêng phải tự đủ nghĩa.
            for item in visible: item['icon'] = NAV_ICONS.get(item['href'], NAV_ICONS.get(group['label'], ''))
            groups.append(dict(label=group['label'], section=group['section'], items=visible, active=any(item['active'] for item in visible), icon=NAV_ICONS.get(group['label'], '')))
    order = next((o for role, o in GROUP_ORDER if role in user.roles), ())
    rank = {label: i for i, label in enumerate(order)}
    groups.sort(key=lambda g: (SECTIONS.index(g['section']), rank.get(g['label'], len(rank))))
    shown = {item['href']: item for group in groups for item in group['items']}
    wanted = next((t for role, t in ROLE_TABS if role in user.roles), ())
    picks = [(h, l) for h, l in wanted if h in shown]
    picks += [(h, l) for h, l in PHONE_TABS if h in shown and h not in {x for x, _ in picks}]
    tabs = [dict(href=href, label=label, icon=shown[href]['icon'], active=shown[href]['active']) for href, label in picks][:3]
    # Mục đầu menu (không nhóm) không có đường dẫn nhóm: thanh trên chỉ hiện tên trang.
    crumb = next(((group['label'], item['label']) for group in groups for item in group['items'] if item['active'] and group['label']), None)
    roles = ', '.join(label for role, label in ROLE_LABELS.items() if role in user.roles)
    # Người nhiều vai trong khung thợ: tab dưới là nhóm đầu, menu đầy đủ mở từ nút tài khoản.
    personal = [dict(href=h, label=l, hint=t) for h, l, t in PERSONAL if allowed(user, h)] if shell else []
    return dict(groups=groups, tabs=tabs, crumb=crumb, roles=roles, technician=shell, pure=pure_technician(user), home=home_url(user), personal=personal, site=None)
