"""Khách sỉ + dòng tặng kèm trên đơn bán (TUẤN duyệt mẫu Đợt 2 ngày 29/12/2026).

Thêm 2 cột boolean, mặc định false nên dữ liệu cũ giữ nguyên nghĩa: customers.is_wholesale, sales_order_lines.is_gift.
Không đụng tiền, kho, công nợ.
Quay lại: downgrade về 0144 xóa 2 cột (mất dấu Khách sỉ và dấu Tặng kèm đã tích; đơn, giá, tồn kho không đổi).

Revision ID: 0145
Revises: 0144
"""
from alembic import op
import sqlalchemy as sa


revision = '0145'
down_revision = '0144'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('customers', sa.Column('is_wholesale', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('sales_order_lines', sa.Column('is_gift', sa.Boolean(), server_default=sa.text('false'), nullable=False))


def downgrade() -> None:
    op.drop_column('sales_order_lines', 'is_gift')
    op.drop_column('customers', 'is_wholesale')
