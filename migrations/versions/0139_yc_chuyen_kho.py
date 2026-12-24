"""Yêu cầu linh kiện: cột kho được chuyển giao (TUẤN 24/12/2026).

Thủ kho chỉ cấp từ kho mình phụ trách; nút "Chuyển yêu cầu sang kho X" ghi routed_warehouse_code để
Việc của tôi và chuông chỉ báo thủ kho X. Chỉ thêm một cột rỗng được, không đổi tồn, tiền, công nợ.
Quay lại: downgrade về 0138 bỏ khóa ngoại và cột (mất thông tin "đã chuyển sang kho nào" của YC đang chờ).

Revision ID: 0139
Revises: 0138
"""
from alembic import op
import sqlalchemy as sa


revision = '0139'
down_revision = '0138'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('part_requests', sa.Column('routed_warehouse_code', sa.String(length=16), nullable=True))
    op.create_foreign_key('fk_part_requests_routed_warehouse', 'part_requests', 'warehouses', ['routed_warehouse_code'], ['code'])


def downgrade() -> None:
    op.drop_constraint('fk_part_requests_routed_warehouse', 'part_requests', type_='foreignkey')
    op.drop_column('part_requests', 'routed_warehouse_code')
