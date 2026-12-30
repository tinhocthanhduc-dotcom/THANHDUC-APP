"""Khách gửi form trên website: app tự đọc và giao việc (TUẤN 30/12/2026).

- web_form_config: một dòng, địa chỉ cổng web + khóa (mã hóa), giờ đọc gần nhất, lỗi.
- web_requests: mỗi yêu cầu báo giá / đơn web một dòng, người được giao, hạn, kết quả.
Không đụng bảng cũ, tiền, kho, công nợ.
Quay lại: downgrade về 0148. Mất kết nối web và lịch sử yêu cầu trong app; dữ liệu gốc vẫn ở website.

Revision ID: 0149
Revises: 0148
"""
from alembic import op
import sqlalchemy as sa


revision = '0149'
down_revision = '0148'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('web_form_config',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('feed_url', sa.String(length=300), server_default='', nullable=False),
    sa.Column('key_enc', sa.Text(), server_default='', nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ok_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failing_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error', sa.String(length=20), server_default='', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.CheckConstraint('id = 1', name='ck_web_form_config_single'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('web_requests',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ext_id', sa.String(length=60), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('name', sa.String(length=200), server_default='', nullable=False),
    sa.Column('phone', sa.String(length=20), server_default='', nullable=False),
    sa.Column('tax_code', sa.String(length=20), server_default='', nullable=False),
    sa.Column('product', sa.String(length=200), server_default='', nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=True),
    sa.Column('area', sa.String(length=100), server_default='', nullable=False),
    sa.Column('note', sa.Text(), server_default='', nullable=False),
    sa.Column('campaign_code', sa.String(length=40), server_default='', nullable=False),
    sa.Column('utm_source', sa.String(length=30), server_default='', nullable=False),
    sa.Column('page', sa.String(length=300), server_default='', nullable=False),
    sa.Column('order_number', sa.String(length=40), server_default='', nullable=False),
    sa.Column('order_total', sa.BigInteger(), nullable=True),
    sa.Column('customer_code', sa.String(length=16), nullable=True),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('notified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('result', sa.String(length=12), server_default='', nullable=False),
    sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('done_by', sa.Integer(), nullable=True),
    sa.Column('one_done_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.CheckConstraint("(result = '') = (done_at is null)", name='ck_web_requests_done'),
    sa.CheckConstraint("kind in ('quote','order')", name='ck_web_requests_kind'),
    sa.CheckConstraint("result in ('','DA_TRA_LOI','BO','TRUOC_NOI')", name='ck_web_requests_result'),
    sa.ForeignKeyConstraint(['customer_code'], ['customers.code'], ),
    sa.ForeignKeyConstraint(['done_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ext_id')
    )
    op.create_index('ix_web_requests_open', 'web_requests', ['owner_id', 'done_at'], unique=False)
    op.create_index('ix_web_requests_received', 'web_requests', ['received_at', 'id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_web_requests_received', table_name='web_requests')
    op.drop_index('ix_web_requests_open', table_name='web_requests')
    op.drop_table('web_requests')
    op.drop_table('web_form_config')
