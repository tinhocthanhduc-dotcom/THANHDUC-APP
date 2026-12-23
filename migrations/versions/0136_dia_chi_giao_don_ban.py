"""Đơn bán giao tới địa điểm đã lưu của khách + SĐT người nhận (TUẤN duyệt mẫu 23/12/2026).

sales_orders.delivery_site_id: địa điểm (customer_sites) đơn giao tới, trống = địa chỉ chính hoặc địa chỉ gõ tay.
sales_orders.recipient_phone: số điện thoại người nhận in trên phiếu giao, thợ bấm gọi.
Không đổi tiền, công nợ, kho.
Quay lại: downgrade về 0135 xóa hai cột (mất liên kết địa điểm và SĐT người nhận trên đơn; địa chỉ giao, tiền, kho giữ nguyên).

Revision ID: 0136
Revises: 0135
"""
import sqlalchemy as sa
from alembic import op

revision = '0136'
down_revision = '0135'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('sales_orders', sa.Column('delivery_site_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('sales_orders_delivery_site_id_fkey', 'sales_orders', 'customer_sites', ['delivery_site_id'], ['id'])
    op.add_column('sales_orders', sa.Column('recipient_phone', sa.String(32), nullable=False, server_default=''))


def downgrade() -> None:
    op.drop_column('sales_orders', 'recipient_phone')
    op.drop_constraint('sales_orders_delivery_site_id_fkey', 'sales_orders', type_='foreignkey')
    op.drop_column('sales_orders', 'delivery_site_id')
