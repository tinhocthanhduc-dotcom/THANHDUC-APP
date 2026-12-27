"""Trợ lý Zalo trả lời trong nhóm khi được @ (TUẤN duyệt 27/12/2026, đợt 3).

- zalo_chats.bot_answer (mặc định false): giám đốc tích nhóm nội bộ cho bot trả lời. Nhóm có khách thì để tắt.
Chỉ thêm cột, không đổi tiền, kho, công nợ.
Quay lại: downgrade về 0140 bỏ cột (bot lại không trả lời trong nhóm nào).

Revision ID: 0141
Revises: 0140
"""
from alembic import op
import sqlalchemy as sa


revision = '0141'
down_revision = '0140'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zalo_chats', sa.Column('bot_answer', sa.Boolean(), server_default=sa.text('false'), nullable=False))


def downgrade() -> None:
    op.drop_column('zalo_chats', 'bot_answer')
