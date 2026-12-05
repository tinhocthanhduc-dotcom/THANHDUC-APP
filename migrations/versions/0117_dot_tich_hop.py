"""Dot · Tích hợp (TUẤN 05/12/2026): bảng quyền theo thao tác, chống gửi lặp, khóa có hạn.

- dot_permissions: mỗi thao tác một công tắc giám đốc bật/tắt; không có dòng = tắt.
- dot_requests: yêu cầu ghi Dot đã chạy xong theo mã yêu cầu, để gửi lại không tạo trùng.
- ai_keys.expires_at: hạn dùng của khóa (khóa Dot 90 ngày); khóa cũ để trống = không hết hạn.
Không đổi dữ liệu cũ.

Rollback: alembic downgrade 0116. Mất bảng quyền Dot (Dot về tắt hết) và lịch sử chống lặp; phiếu Dot đã tạo vẫn còn,
nhật ký audit_log vẫn còn. Khóa Dot vẫn còn nhưng không còn hạn dùng, nên thu hồi khóa Dot trước khi rollback.

Revision ID: 0117
Revises: 0116
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0117'
down_revision = '0116'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ai_keys', sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        'dot_permissions',
        sa.Column('code', sa.String(length=48), nullable=False),
        sa.Column('enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.Column('updated_by', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id']),
        sa.PrimaryKeyConstraint('code'),
    )
    op.create_table(
        'dot_requests',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('request_id', sa.String(length=64), nullable=False),
        sa.Column('action', sa.String(length=48), nullable=False),
        sa.Column('body_hash', sa.String(length=64), nullable=False),
        sa.Column('entity', sa.String(length=32), nullable=False),
        sa.Column('entity_id', sa.String(length=32), nullable=False),
        sa.Column('response', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('key_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['key_id'], ['ai_keys.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('request_id'),
    )


def downgrade():
    op.drop_table('dot_requests')
    op.drop_table('dot_permissions')
    op.drop_column('ai_keys', 'expires_at')
