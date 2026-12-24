"""Thuế VAT mặc định đổi được trong Thiết lập tài chính (TUẤN duyệt 23/12/2026, chuẩn bị VAT 10% từ 01/01/2027).

- quick_quotes.vat_rate: thuế suất lúc lập/sửa phiếu Hỏi giá. Phiếu lưu giá gồm VAT, bản in/link /hg tách chưa VAT và
  tiền thuế theo đúng số này, nên đổi thuế mặc định không làm phiếu đã gửi hiện khác. Phiếu cũ điền 8.
- repair_inspection_items ck_repair_inspection_items_custom_gross: bỏ ràng buộc giá chốt gồm VAT = chưa VAT × 1,08;
  thay bằng gồm VAT nằm trong khoảng chưa VAT đến chưa VAT × 1,10 (+1 đồng) để dùng được 10%.
- Thuế VAT mặc định lưu ở pl_settings key VAT_MAC_DINH; không tạo dòng, chưa có dòng = 8% như cũ.
Không đổi tiền, công nợ, kho của chứng từ đã có.
Quay lại: downgrade về 0137 xóa cột quick_quotes.vat_rate và đặt lại ràng buộc × 1,08 (chỉ chạy được khi chưa có giá chốt
gồm VAT theo 10%; có thì phải xóa custom_gross các dòng đó trước). Dòng VAT_MAC_DINH trong pl_settings xóa tay nếu cần.

Revision ID: 0138
Revises: 0137
"""
import sqlalchemy as sa
from alembic import op

revision = '0138'
down_revision = '0137'
branch_labels = None
depends_on = None

OLD_CHECK = 'custom_gross is null or (custom_price is not null and abs(custom_gross - custom_price * 1.08) <= 1)'
NEW_CHECK = 'custom_gross is null or (custom_price is not null and custom_gross >= custom_price and custom_gross <= custom_price * 1.1 + 1)'


def upgrade() -> None:
    op.add_column('quick_quotes', sa.Column('vat_rate', sa.Integer(), nullable=False, server_default='8'))
    op.drop_constraint('ck_repair_inspection_items_custom_gross', 'repair_inspection_items', type_='check')
    op.create_check_constraint('ck_repair_inspection_items_custom_gross', 'repair_inspection_items', NEW_CHECK)


def downgrade() -> None:
    op.drop_constraint('ck_repair_inspection_items_custom_gross', 'repair_inspection_items', type_='check')
    op.create_check_constraint('ck_repair_inspection_items_custom_gross', 'repair_inspection_items', OLD_CHECK)
    op.drop_column('quick_quotes', 'vat_rate')
