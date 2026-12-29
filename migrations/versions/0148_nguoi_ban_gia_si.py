"""Người bán trên đơn + giá sỉ một mức (TUẤN duyệt mẫu Đợt 5 ngày 29/12/2026).

- sales_orders.seller_id (trống = người lập đơn): người bán thật khi lập hộ; báo cáo và hoa hồng kinh doanh tính theo người này.
- products.wholesale_price (mặc định 0 = chưa có giá sỉ, khách sỉ mua theo giá lẻ), giá chưa VAT, số nguyên VNĐ.
Không sửa dữ liệu cũ, không đụng tiền, kho, công nợ.
Quay lại: downgrade về 0147. Hai cột bị xóa: đơn lập hộ trở về tính theo người lập, giá sỉ đã nhập mất.

Revision ID: 0148
Revises: 0147
"""
from alembic import op
import sqlalchemy as sa


revision = '0148'
down_revision = '0147'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('products', sa.Column('wholesale_price', sa.BigInteger(), server_default=sa.text('0'), nullable=False))
    op.create_check_constraint('ck_products_wholesale_price', 'products', 'wholesale_price >= 0')
    op.add_column('sales_orders', sa.Column('seller_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_sales_orders_seller_id', 'sales_orders', 'users', ['seller_id'], ['id'])


def downgrade() -> None:
    op.drop_constraint('fk_sales_orders_seller_id', 'sales_orders', type_='foreignkey')
    op.drop_column('sales_orders', 'seller_id')
    op.drop_constraint('ck_products_wholesale_price', 'products', type_='check')
    op.drop_column('products', 'wholesale_price')
