"""Làn "Việc ONE giao" (TUẤN 29/12/2026).

- one_lane: một dòng cài đặt, công tắc nhận từng loại việc ONE giao (mặc định đều nhận như trước) và trần tin mỗi ngày (20).
  Dòng này do app tự tạo khi mở trang lần đầu.
- one_outbox.reason: mã lý do app bỏ tin ONE giao, để báo về ONE. Dòng cũ để trống.
Không đụng tiền, kho, công nợ.
Quay lại: downgrade về 0146. Mất cài đặt công tắc/trần và mã lý do; chữ lý do vẫn còn ở one_outbox.error.

Revision ID: 0147
Revises: 0146
"""
from alembic import op
import sqlalchemy as sa


revision = '0147'
down_revision = '0146'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('one_lane',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('take_debt', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('take_repurchase', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('take_other', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('take_targets', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('daily_max', sa.Integer(), server_default='20', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.CheckConstraint('daily_max between 0 and 500', name='ck_one_lane_daily_max'),
    sa.CheckConstraint('id = 1', name='ck_one_lane_single'),
    sa.PrimaryKeyConstraint('id')
    )
    op.add_column('one_outbox', sa.Column('reason', sa.String(length=16), server_default='', nullable=False))


def downgrade() -> None:
    op.drop_column('one_outbox', 'reason')
    op.drop_table('one_lane')
