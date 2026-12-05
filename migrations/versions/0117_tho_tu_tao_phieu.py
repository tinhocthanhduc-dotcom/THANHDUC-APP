"""Thợ tự tạo phiếu phát sinh (TUẤN duyệt 05/12/2026).

Thêm vào service_tickets: tech_created (thợ tự tạo), lead_source (khách đến từ), confirmed_at/confirmed_by
(điều phối xác nhận). Phiếu cũ: tech_created=false, không cần xác nhận. Không đổi dữ liệu cũ.

Rollback: alembic downgrade 0116. Các cột trên bị xóa: phiếu thợ tự tạo trở thành phiếu thường
(mất dấu "thợ tự tạo" và lần xác nhận; hoa hồng tính như phiếu được giao).

Revision ID: 0117
Revises: 0116
"""
import sqlalchemy as sa
from alembic import op

revision = '0117'
down_revision = '0116'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('service_tickets', sa.Column('tech_created', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('service_tickets', sa.Column('lead_source', sa.String(length=16), server_default='', nullable=False))
    op.add_column('service_tickets', sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('service_tickets', sa.Column('confirmed_by', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_service_tickets_confirmed_by', 'service_tickets', 'users', ['confirmed_by'], ['id'])
    op.create_check_constraint('ck_service_tickets_lead_source', 'service_tickets', "lead_source in ('','GOI_THO','TAI_CHO','GIOI_THIEU')")
    op.create_check_constraint('ck_service_tickets_confirmed', 'service_tickets', '(confirmed_at is null) = (confirmed_by is null)')


def downgrade():
    op.drop_constraint('ck_service_tickets_confirmed', 'service_tickets', type_='check')
    op.drop_constraint('ck_service_tickets_lead_source', 'service_tickets', type_='check')
    op.drop_constraint('fk_service_tickets_confirmed_by', 'service_tickets', type_='foreignkey')
    op.drop_column('service_tickets', 'confirmed_by')
    op.drop_column('service_tickets', 'confirmed_at')
    op.drop_column('service_tickets', 'lead_source')
    op.drop_column('service_tickets', 'tech_created')
