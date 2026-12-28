"""Nhóm Zalo chung báo cả phiếu sản xuất (TUẤN 28/12/2026): thêm loại tin SAN_XUAT vào zalo_group_feed.kind.

Chỉ nới ràng buộc kiểm tra, không đổi dữ liệu, tiền, kho.
Quay lại: downgrade về 0142 xóa các dòng SAN_XUAT trong nhật ký tin nhóm rồi trả ràng buộc cũ.

Revision ID: 0143
Revises: 0142
"""
from alembic import op


revision = '0143'
down_revision = '0142'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint('ck_zalo_group_feed_kind', 'zalo_group_feed', type_='check')
    op.create_check_constraint('ck_zalo_group_feed_kind', 'zalo_group_feed',
                               "kind in ('CHAO','DON_BAN','DICH_VU','GIAO_THO','XONG','HUY','SANG','SAN_XUAT')")


def downgrade() -> None:
    op.execute("DELETE FROM zalo_group_feed WHERE kind = 'SAN_XUAT'")
    op.drop_constraint('ck_zalo_group_feed_kind', 'zalo_group_feed', type_='check')
    op.create_check_constraint('ck_zalo_group_feed_kind', 'zalo_group_feed',
                               "kind in ('CHAO','DON_BAN','DICH_VU','GIAO_THO','XONG','HUY','SANG')")
