"""ZNS xác nhận đơn + hỏi thăm do ONE chọn khách (TUẤN 16/12/2026, 2 mẫu Zalo đã duyệt).

- zalo_oa_config.template_don_hang: Template ID mẫu "Xác nhận tạo đơn hàng thành công".
- zns_order_confirms: mỗi đơn chốt tối đa 1 tin xác nhận (app tự gửi, app/zns_don_hang.py).
- zns_messages.one_ref / one_reported_at: tin hỏi thăm do Office AI ONE chọn khách, đã báo kết quả về ONE chưa.
Không đổi tiền, kho, nợ.
Quay lại: downgrade về 0128 (xóa bảng zns_order_confirms và 3 cột; tin đã gửi vẫn ở phía Zalo).

Revision ID: 0129
Revises: 0128
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0129'
down_revision = '0128'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zalo_oa_config', sa.Column('template_don_hang', sa.String(length=20), server_default='', nullable=False))
    op.add_column('zns_messages', sa.Column('one_ref', sa.String(length=36), nullable=True))
    op.add_column('zns_messages', sa.Column('one_reported_at', sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint('zns_messages_one_ref_key', 'zns_messages', ['one_ref'])
    op.create_table(
        'zns_order_confirms',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('order_id', sa.BigInteger(), nullable=False),
        sa.Column('customer_code', sa.String(length=16), nullable=False),
        sa.Column('phone', sa.String(length=11), server_default='', nullable=False),
        sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('status', sa.String(length=8), server_default='CHO', nullable=False),
        sa.Column('tracking_id', sa.String(length=48), nullable=False),
        sa.Column('msg_id', sa.String(length=64), server_default='', nullable=False),
        sa.Column('error', sa.Text(), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('CHO','DANG','DA_GUI','LOI','BO')", name='ck_zns_order_confirms_status'),
        sa.ForeignKeyConstraint(['customer_code'], ['customers.code']),
        sa.ForeignKeyConstraint(['order_id'], ['sales_orders.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('order_id', name='uq_zns_order_confirms_order'),
        sa.UniqueConstraint('tracking_id', name='uq_zns_order_confirms_tracking'),
    )
    op.create_index('ix_zns_order_confirms_customer_code', 'zns_order_confirms', ['customer_code'])


def downgrade() -> None:
    op.drop_index('ix_zns_order_confirms_customer_code', table_name='zns_order_confirms')
    op.drop_table('zns_order_confirms')
    op.drop_constraint('zns_messages_one_ref_key', 'zns_messages', type_='unique')
    op.drop_column('zns_messages', 'one_reported_at')
    op.drop_column('zns_messages', 'one_ref')
    op.drop_column('zalo_oa_config', 'template_don_hang')
