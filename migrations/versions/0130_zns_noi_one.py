"""ZNS hỏi thăm do Office AI ONE chọn khách (TUẤN 16/12/2026 chọn: giữ #529, chỉ nối ONE).

zns_messages thêm one_ref (mã lượt hỏi thăm của ONE, duy nhất) và one_reported_at (lúc đã báo ONE kết quả).
Không đổi tiền, kho, nợ.
Quay lại: downgrade về 0129 bỏ 2 cột (mất dấu lượt ONE đã báo; ONE tự hết hạn lượt chưa báo sau 7 ngày).

Revision ID: 0130
Revises: 0129
"""
import sqlalchemy as sa
from alembic import op

revision = '0130'
down_revision = '0129'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zns_messages', sa.Column('one_ref', sa.String(40)))
    op.add_column('zns_messages', sa.Column('one_reported_at', sa.DateTime(timezone=True)))
    op.create_unique_constraint('uq_zns_messages_one_ref', 'zns_messages', ['one_ref'])


def downgrade() -> None:
    op.drop_constraint('uq_zns_messages_one_ref', 'zns_messages', type_='unique')
    op.drop_column('zns_messages', 'one_reported_at')
    op.drop_column('zns_messages', 'one_ref')
