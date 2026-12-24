"""Hỏi giá sửa bản 3 đợt 2: nhiều máy một báo giá + mẫu báo giá chung (TUẤN duyệt mẫu 22/12/2026).

Thêm 2 cột vào quick_quotes:
- machines: danh sách máy (model, hiện tượng, số lượng, lựa chọn sửa dòng); dòng giá của máy nào gắn "may" trong lines.
  Phiếu một máy để trống, giữ đúng như bản 2.
- template: mẫu in đã chụp khi lưu phiếu (tiêu đề, giải thích cấp, điều khoản, số ngày hiệu lực). Phiếu cũ để trống, in mẫu gốc.
Mẫu chung giám đốc sửa lưu ở quote_terms key MAU_HOI_GIA (bảng có sẵn, không đổi cấu trúc).
Không đổi tiền, công nợ, kho.
Quay lại: downgrade về 0134 xóa 2 cột. Phiếu nhiều máy đã lập sẽ chỉ còn tên model tóm tắt và các dòng giá (không mở lại sửa từng máy).

Revision ID: 0135
Revises: 0134
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0135'
down_revision = '0134'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('quick_quotes', sa.Column('machines', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False))
    op.add_column('quick_quotes', sa.Column('template', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False))


def downgrade() -> None:
    op.drop_column('quick_quotes', 'template')
    op.drop_column('quick_quotes', 'machines')
