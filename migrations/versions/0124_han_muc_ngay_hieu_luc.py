"""C2 Sổ quy tắc (TUẤN duyệt mẫu 09/12/2026): hạn mức duyệt có ngày hiệu lực.

Đổi hạn mức giữa tháng mặc định áp từ ngày 1 tháng sau (anh chọn được ngày khác). Mức chờ áp lưu ở
pending_value + pending_from; tới ngày thì app tự dùng mức mới.
Quay lại: downgrade xóa 3 cột (mức đang chờ áp bị bỏ, mức đang chạy giữ nguyên).

Revision ID: 0124
Revises: 0123
"""
import sqlalchemy as sa
from alembic import op

revision = '0124'
down_revision = '0123'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('approval_limits', sa.Column('pending_value', sa.BigInteger(), nullable=True))
    op.add_column('approval_limits', sa.Column('pending_from', sa.Date(), nullable=True))
    op.add_column('approval_limits', sa.Column('pending_by', sa.Integer(), sa.ForeignKey('users.id', name='fk_approval_limits_pending_by'), nullable=True))
    op.create_check_constraint('ck_approval_limits_pending', 'approval_limits',
                               '(pending_value is null) = (pending_from is null) and (pending_value is null or pending_value >= 0)')


def downgrade():
    op.drop_constraint('ck_approval_limits_pending', 'approval_limits', type_='check')
    op.drop_column('approval_limits', 'pending_by')
    op.drop_column('approval_limits', 'pending_from')
    op.drop_column('approval_limits', 'pending_value')
