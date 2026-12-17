"""Nhắc xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026).

Bảng invoice_requests: thợ tích "Khách cần xuất hóa đơn" khi hoàn thành phiếu dịch vụ (đợt 2: đơn bán); kế toán
đánh dấu Đã xuất (số + ngày) hoặc Không xuất (lý do). zalo_chats.invoice_notice: nhóm Zalo công việc nhận tin.
Không đổi tiền, công nợ, kho.
Quay lại: downgrade về 0131 xóa bảng và cột (mất danh sách yêu cầu xuất hóa đơn; phiếu, tiền, kho giữ nguyên).

Revision ID: 0132
Revises: 0131
"""
import sqlalchemy as sa
from alembic import op

revision = '0132'
down_revision = '0131'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zalo_chats', sa.Column('invoice_notice', sa.Boolean(), nullable=False, server_default=sa.text('false')))
    op.create_table(
        'invoice_requests',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('ticket_id', sa.BigInteger(), sa.ForeignKey('service_tickets.id'), nullable=True),
        sa.Column('order_id', sa.BigInteger(), sa.ForeignKey('sales_orders.id'), nullable=True),
        sa.Column('customer_code', sa.String(16), sa.ForeignKey('customers.code'), nullable=False),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('status', sa.String(12), nullable=False, server_default='CHO_XUAT'),
        sa.Column('invoice_number', sa.String(32), nullable=False, server_default=''),
        sa.Column('invoice_date', sa.Date(), nullable=True),
        sa.Column('reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('requested_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('requested_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('decided_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('notified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('is_test', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.CheckConstraint("status in ('CHO_XUAT','DA_XUAT','KHONG_XUAT')", name='ck_invoice_requests_status'),
        sa.CheckConstraint('num_nonnulls(ticket_id, order_id) = 1', name='ck_invoice_requests_source'),
        sa.CheckConstraint("status <> 'DA_XUAT' or (invoice_number <> '' and invoice_date is not null)", name='ck_invoice_requests_done'),
        sa.CheckConstraint("status <> 'KHONG_XUAT' or reason <> ''", name='ck_invoice_requests_skip'),
    )
    op.create_index('uq_invoice_requests_ticket', 'invoice_requests', ['ticket_id'], unique=True, postgresql_where=sa.text('ticket_id is not null'))
    op.create_index('uq_invoice_requests_order', 'invoice_requests', ['order_id'], unique=True, postgresql_where=sa.text('order_id is not null'))
    op.create_index('ix_invoice_requests_status', 'invoice_requests', ['status', 'requested_at', 'id'])


def downgrade() -> None:
    op.drop_index('ix_invoice_requests_status', table_name='invoice_requests')
    op.drop_index('uq_invoice_requests_order', table_name='invoice_requests')
    op.drop_index('uq_invoice_requests_ticket', table_name='invoice_requests')
    op.drop_table('invoice_requests')
    op.drop_column('zalo_chats', 'invoice_notice')
