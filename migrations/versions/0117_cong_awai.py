"""Cổng AWAI R1 (Siêu Tốc Việt), TUẤN 02/12/2026: mã gắn nhân viên + nhật ký yêu cầu (chống lặp, giới hạn tần suất).

Chỉ thêm 2 bảng mới, không đổi bảng cũ. Quay lại: alembic downgrade 0116 (xóa 2 bảng, không đụng dữ liệu nghiệp vụ).

Revision ID: 0117
Revises: 0116
"""
from alembic import op
import sqlalchemy as sa

revision = '0117'
down_revision = '0116'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'awai_user_links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('prefix', sa.String(16), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False),
        sa.Column('subject', sa.String(64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('token_hash', name='awai_user_links_token_hash_key'),
        sa.UniqueConstraint('subject', name='awai_user_links_subject_key'),
    )
    op.create_index('uq_awai_user_links_active', 'awai_user_links', ['user_id'], unique=True,
                    postgresql_where=sa.text('revoked_at is null'))
    op.create_table(
        'awai_requests',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('request_id', sa.String(64), nullable=False),
        sa.Column('key_id', sa.Integer(), sa.ForeignKey('ai_keys.id'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('tool', sa.String(40), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error_code', sa.String(32), server_default='', nullable=False),
        sa.Column('rows', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('request_id', name='uq_awai_requests_request_id'),
    )
    op.create_index('ix_awai_requests_key_at', 'awai_requests', ['key_id', 'created_at'])
    op.create_index('ix_awai_requests_user_at', 'awai_requests', ['user_id', 'created_at'])
    op.create_index('ix_awai_requests_created_at', 'awai_requests', ['created_at'])


def downgrade():
    op.drop_index('ix_awai_requests_created_at', table_name='awai_requests')
    op.drop_index('ix_awai_requests_user_at', table_name='awai_requests')
    op.drop_index('ix_awai_requests_key_at', table_name='awai_requests')
    op.drop_table('awai_requests')
    op.drop_index('uq_awai_user_links_active', table_name='awai_user_links')
    op.drop_table('awai_user_links')
