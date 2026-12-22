"""Hỏi giá sửa bản 3 đợt 1: sửa từng dòng, phụ phí, ghi chú in (TUẤN duyệt mẫu 22/12/2026).

Thêm 2 cột vào quick_quotes:
- print_note: ghi chú in trên báo giá (A4, link khách, tin Zalo), riêng từng phiếu.
- line_edits: lựa chọn sửa dòng (tên in, mô tả, bảo hành, thứ tự, dòng đã bỏ, tên/giá/bỏ phụ phí) để mở lại Sửa phiếu.
Không đổi tiền, công nợ, kho. Phiếu cũ: cột mới để trống, in và tin như trước.
Quay lại: downgrade về 0133 xóa 2 cột (mất ghi chú in và lựa chọn sửa dòng; tên/mô tả đã chụp trong lines vẫn giữ).

Revision ID: 0134
Revises: 0133
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0134'
down_revision = '0133'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('quick_quotes', sa.Column('print_note', sa.Text(), server_default='', nullable=False))
    op.add_column('quick_quotes', sa.Column('line_edits', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False))


def downgrade() -> None:
    op.drop_column('quick_quotes', 'line_edits')
    op.drop_column('quick_quotes', 'print_note')
