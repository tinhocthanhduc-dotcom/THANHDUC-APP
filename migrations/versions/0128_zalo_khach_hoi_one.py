"""Người lạ nhắn Zalo → khách hỏi ONE (TUẤN 13/12/2026): app nhớ chat đã gửi ONE.

zalo_chats.one_inquiry_at: lúc ONE nhận chat này thành khách hỏi; one_replied_at: lúc đã báo ONE giờ người của công ty
trả lời. Nhờ vậy chat được gắn khách/nhân viên sau khi gửi vẫn được báo "đã trả lời" (review #523 M1), trong 7 ngày.
Không đổi tiền, kho, nợ.
Quay lại: downgrade về 0127 (bỏ 2 cột).

Revision ID: 0128
Revises: 0127
"""
import sqlalchemy as sa
from alembic import op

revision = '0128'
down_revision = '0127'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zalo_chats', sa.Column('one_inquiry_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('zalo_chats', sa.Column('one_replied_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_zalo_chats_one_inquiry', 'zalo_chats', ['one_inquiry_at'],
                    postgresql_where=sa.text('one_inquiry_at IS NOT NULL AND one_replied_at IS NULL'))


def downgrade() -> None:
    op.drop_index('ix_zalo_chats_one_inquiry', table_name='zalo_chats')
    op.drop_column('zalo_chats', 'one_replied_at')
    op.drop_column('zalo_chats', 'one_inquiry_at')
