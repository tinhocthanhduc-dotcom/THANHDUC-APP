"""Nhóm Zalo chung nhận tin chào 07:30 + đơn bán chốt / phiếu dịch vụ mới có số thứ tự (TUẤN 28/12/2026).

- zalo_chats.order_feed (mặc định false): giám đốc tích nhóm nhận tin.
- zalo_group_feed: nhật ký mỗi tin đã gửi (khóa duy nhất chống trùng, số thứ tự theo ngày).
Chỉ thêm cột/bảng mới, không đổi tiền, kho, công nợ.
Quay lại: downgrade về 0141 xóa bảng zalo_group_feed và cột order_feed (app ngừng gửi tin nhóm này).

Revision ID: 0142
Revises: 0141
"""
from alembic import op
import sqlalchemy as sa


revision = '0142'
down_revision = '0141'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zalo_chats', sa.Column('order_feed', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.create_table(
        'zalo_group_feed',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=60), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=True),
        sa.Column('ref_id', sa.BigInteger(), nullable=True),
        sa.Column('message_id', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind in ('CHAO','DON_BAN','DICH_VU','GIAO_THO','XONG','HUY','SANG')", name='ck_zalo_group_feed_kind'),
        sa.ForeignKeyConstraint(['message_id'], ['zalo_messages.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key', name='uq_zalo_group_feed_key'),
        sa.UniqueConstraint('day', 'seq', name='uq_zalo_group_feed_day_seq'),
    )


def downgrade() -> None:
    op.drop_table('zalo_group_feed')
    op.drop_column('zalo_chats', 'order_feed')
