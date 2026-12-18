"""Phiếu thợ tự tạo: thêm nguồn khách "Khách tới cửa hàng" (TUẤN 18/12/2026).

Khách mang hộp mực tới nạp lấy liền, gắn mực, vệ sinh tại cửa hàng: thợ chọn Sửa tại chỗ + Khách tới cửa hàng.
Chỉ nới ràng buộc ck_service_tickets_lead_source thêm giá trị CUA_HANG. Không đổi tiền, công nợ, kho.
Quay lại: downgrade về 0132 đổi các phiếu CUA_HANG thành '' (không ghi nguồn) rồi đặt lại ràng buộc cũ.

Revision ID: 0133
Revises: 0132
"""
from alembic import op

revision = '0133'
down_revision = '0132'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint('ck_service_tickets_lead_source', 'service_tickets', type_='check')
    op.create_check_constraint('ck_service_tickets_lead_source', 'service_tickets',
                               "lead_source in ('','GOI_THO','TAI_CHO','GIOI_THIEU','CUA_HANG')")


def downgrade() -> None:
    op.execute("update service_tickets set lead_source='' where lead_source='CUA_HANG'")
    op.drop_constraint('ck_service_tickets_lead_source', 'service_tickets', type_='check')
    op.create_check_constraint('ck_service_tickets_lead_source', 'service_tickets',
                               "lead_source in ('','GOI_THO','TAI_CHO','GIOI_THIEU')")
