"""Khách lẻ chung + nguồn khách "Đi ngang cửa hàng" (TUẤN duyệt mẫu Đợt 3 ngày 29/12/2026).

- customers.is_walk_in (boolean, mặc định false) + chỉ mục duy nhất: cả hệ thống chỉ có một khách "Khách lẻ".
  Bản ghi Khách lẻ do app tự tạo ở lần bán đầu tiên, migration không thêm dữ liệu.
- Nới ràng buộc lead_source của sales_orders và quotes: thêm mã CUA_HANG.
Không đụng tiền, kho, công nợ.
Quay lại: downgrade về 0145. Đơn / báo giá có nguồn CUA_HANG đổi thành KHAC; cột is_walk_in bị xóa nên
khách "Khách lẻ" (nếu đã tạo) thành khách thường, đơn của khách đó giữ nguyên.

Revision ID: 0146
Revises: 0145
"""
from alembic import op
import sqlalchemy as sa


revision = '0146'
down_revision = '0145'
branch_labels = None
depends_on = None

_OLD = "'WEB','GOOGLE_MAPS','FACEBOOK','ZALO','SHOPEE','TIKTOK_SHOP','KHACH_CU','GIOI_THIEU','KHAC'"
_NEW = "'WEB','GOOGLE_MAPS','FACEBOOK','ZALO','SHOPEE','TIKTOK_SHOP','KHACH_CU','GIOI_THIEU','CUA_HANG','KHAC'"


def _lead(codes: str) -> None:
    for table in ('sales_orders', 'quotes'):
        op.drop_constraint(f'ck_{table}_lead_source', table, type_='check')
        op.create_check_constraint(f'ck_{table}_lead_source', table, f'lead_source is null or lead_source in ({codes})')


def upgrade() -> None:
    op.add_column('customers', sa.Column('is_walk_in', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.create_index('uq_customers_walk_in', 'customers', ['is_walk_in'], unique=True, postgresql_where=sa.text('is_walk_in'))
    _lead(_NEW)


def downgrade() -> None:
    for table in ('sales_orders', 'quotes'):
        op.execute(f"update {table} set lead_source = 'KHAC' where lead_source = 'CUA_HANG'")
    _lead(_OLD)
    op.drop_index('uq_customers_walk_in', table_name='customers', postgresql_where=sa.text('is_walk_in'))
    op.drop_column('customers', 'is_walk_in')
