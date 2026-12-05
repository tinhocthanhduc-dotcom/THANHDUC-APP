"""Dot tự chốt đơn / tự giao việc (TUẤN 05/12/2026): nhật ký cổng Zalo nhận thêm 2 quyết định TU_CHOT, TU_GIAO.

Chỉ đổi ràng buộc kiểm tra giá trị cột zalo_auto_actions.decision, không thêm bảng hay cột.
Quay lại: downgrade trả ràng buộc cũ (cần xóa trước các dòng TU_CHOT / TU_GIAO nếu đã có).

Revision ID: 0121
Revises: 0120
"""
from alembic import op

revision = '0121'
down_revision = '0120'
branch_labels = None
depends_on = None

OLD = "decision in ('GUI','CHO_DUYET','BO_QUA','CHUYEN_NGUOI','NGUNG_NHAN','NHAN_LAI','LOI')"
NEW = "decision in ('GUI','CHO_DUYET','BO_QUA','CHUYEN_NGUOI','NGUNG_NHAN','NHAN_LAI','LOI','TU_CHOT','TU_GIAO')"


def upgrade():
    op.drop_constraint('ck_zalo_auto_actions_decision', 'zalo_auto_actions', type_='check')
    op.create_check_constraint('ck_zalo_auto_actions_decision', 'zalo_auto_actions', NEW)


def downgrade():
    op.drop_constraint('ck_zalo_auto_actions_decision', 'zalo_auto_actions', type_='check')
    op.create_check_constraint('ck_zalo_auto_actions_decision', 'zalo_auto_actions', OLD)
