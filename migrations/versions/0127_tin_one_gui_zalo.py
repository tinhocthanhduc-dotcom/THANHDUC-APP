"""Gửi Zalo tin anh duyệt trong ONE (TUẤN 13/12/2026): bảng one_outbox.

Mỗi dòng là một tin ONE giao (id ONE làm khóa chính) để không bao giờ gửi một tin hai lần, kể cả khi ONE trả lại tin
chưa nhận được kết quả. Không đổi tiền, kho, nợ.
Quay lại: downgrade về 0126 (xóa bảng one_outbox).

Revision ID: 0127
Revises: 0126
"""
import sqlalchemy as sa
from alembic import op

revision = '0127'
down_revision = '0126'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'one_outbox',
        sa.Column('one_id', sa.String(36), primary_key=True),
        sa.Column('customer_code', sa.String(32), nullable=False),
        sa.Column('kind', sa.String(40), nullable=False, server_default=''),
        sa.Column('chat_pk', sa.Integer(), sa.ForeignKey('zalo_chats.id'), nullable=True),
        sa.Column('zalo_message_id', sa.BigInteger(), sa.ForeignKey('zalo_messages.id'), nullable=True),
        sa.Column('result', sa.String(8), nullable=False, server_default=''),
        sa.Column('error', sa.String(300), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('reported_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("result in ('','sent','no_chat','failed')", name='ck_one_outbox_result'),
    )
    op.create_index('ix_one_outbox_unreported', 'one_outbox', ['reported_at', 'created_at'])


def downgrade() -> None:
    op.drop_index('ix_one_outbox_unreported', table_name='one_outbox')
    op.drop_table('one_outbox')
