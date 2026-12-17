"""Serial máy ghi sẵn trên dòng đơn bán (TUẤN 17/12/2026: đơn bán có nhập serial thì thợ không phải nhập lại khi giao).

sales_order_lines thêm serials (mảng, mặc định rỗng). Lúc giao, dòng nào không gửi serial thì app dùng serial
còn chưa giao trên dòng đơn. Không đổi tiền, kho, nợ.
Quay lại: downgrade về 0130 bỏ cột (mất serial ghi sẵn chưa giao; serial đã giao vẫn ở sales_delivery_serials/Thiết bị).

Revision ID: 0131
Revises: 0130
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0131'
down_revision = '0130'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('sales_order_lines', sa.Column('serials', postgresql.ARRAY(sa.String(64)), nullable=False, server_default='{}'))


def downgrade() -> None:
    op.drop_column('sales_order_lines', 'serials')
