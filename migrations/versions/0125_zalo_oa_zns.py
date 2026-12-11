"""Zalo OA + tin ZNS (TUẤN 11/12/2026): kết nối OA, đợt tin ZNS duyệt tay, số khách không nhận.

Bốn bảng mới, không sửa bảng cũ: zalo_oa_config (một dòng, khóa/token mã hóa), zns_batches (đợt tin: kinh doanh lập,
giám đốc duyệt), zns_messages (từng tin, tracking_id duy nhất chống gửi trùng), zns_blocks (số không muốn nhận).
Quay lại: downgrade xóa 4 bảng; tin đã gửi qua Zalo vẫn ở phía Zalo, chỉ mất nhật ký trong app.

Revision ID: 0125
Revises: 0124
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = '0125'
down_revision = '0124'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'zalo_oa_config',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('app_id', sa.String(40), nullable=False, server_default=''),
        sa.Column('secret_enc', sa.Text(), nullable=False, server_default=''),
        sa.Column('access_enc', sa.Text(), nullable=False, server_default=''),
        sa.Column('refresh_enc', sa.Text(), nullable=False, server_default=''),
        sa.Column('access_until', sa.DateTime(timezone=True)),
        sa.Column('refresh_until', sa.DateTime(timezone=True)),
        sa.Column('oa_id', sa.String(40), nullable=False, server_default=''),
        sa.Column('connected_at', sa.DateTime(timezone=True)),
        sa.Column('connected_by', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('last_error', sa.Text(), nullable=False, server_default=''),
        sa.Column('oauth_state', sa.String(64), nullable=False, server_default=''),
        sa.Column('oauth_verifier_enc', sa.Text(), nullable=False, server_default=''),
        sa.Column('verify_code', sa.String(120), nullable=False, server_default=''),
        sa.Column('template_hoi_tham', sa.String(20), nullable=False, server_default=''),
        sa.Column('template_nhac_muc', sa.String(20), nullable=False, server_default=''),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.CheckConstraint('id = 1', name='ck_zalo_oa_config_single'),
    )
    op.create_table(
        'zns_batches',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='CHO_DUYET'),
        sa.Column('template_id', sa.String(20), nullable=False),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('approved_by', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('approved_at', sa.DateTime(timezone=True)),
        sa.Column('done_at', sa.DateTime(timezone=True)),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.CheckConstraint("kind in ('HOI_THAM','NHAC_MUC')", name='ck_zns_batches_kind'),
        sa.CheckConstraint("status in ('CHO_DUYET','DANG_GUI','TAM_DUNG','XONG','DA_BO')", name='ck_zns_batches_status'),
        sa.CheckConstraint("(status in ('CHO_DUYET','DA_BO')) = (approved_at is null)", name='ck_zns_batches_approved'),
    )
    op.create_index('ix_zns_batches_open', 'zns_batches', ['kind'], unique=True,
                    postgresql_where=sa.text("status in ('CHO_DUYET','DANG_GUI','TAM_DUNG')"))
    op.create_table(
        'zns_messages',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger(), sa.ForeignKey('zns_batches.id'), nullable=False),
        sa.Column('customer_code', sa.String(16), sa.ForeignKey('customers.code'), nullable=False),
        sa.Column('ticket_id', sa.BigInteger(), sa.ForeignKey('service_tickets.id')),
        sa.Column('phone', sa.String(11), nullable=False),
        sa.Column('params', JSONB(), nullable=False, server_default='{}'),
        sa.Column('status', sa.String(8), nullable=False, server_default='CHO'),
        sa.Column('tracking_id', sa.String(48), nullable=False),
        sa.Column('msg_id', sa.String(64), nullable=False, server_default=''),
        sa.Column('error', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('sent_at', sa.DateTime(timezone=True)),
        sa.CheckConstraint("status in ('CHO','BO','DANG','DA_GUI','LOI')", name='ck_zns_messages_status'),
        sa.UniqueConstraint('tracking_id', name='uq_zns_messages_tracking'),
    )
    op.create_index('ix_zns_messages_batch_id', 'zns_messages', ['batch_id'])
    op.create_index('ix_zns_messages_customer', 'zns_messages', ['customer_code', 'created_at'])
    op.create_index('ix_zns_messages_ticket', 'zns_messages', ['ticket_id'])
    op.create_table(
        'zns_blocks',
        sa.Column('phone', sa.String(11), primary_key=True),
        sa.Column('customer_code', sa.String(16), sa.ForeignKey('customers.code')),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('zns_blocks')
    op.drop_index('ix_zns_messages_ticket', table_name='zns_messages')
    op.drop_index('ix_zns_messages_customer', table_name='zns_messages')
    op.drop_index('ix_zns_messages_batch_id', table_name='zns_messages')
    op.drop_table('zns_messages')
    op.drop_index('ix_zns_batches_open', table_name='zns_batches')
    op.drop_table('zns_batches')
    op.drop_table('zalo_oa_config')
