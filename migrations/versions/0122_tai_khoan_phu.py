"""Tài khoản phụ của cùng một người (TUẤN duyệt 08/12/2026): users.main_user_id.

Ví dụ Thạnh_KT là tài khoản phụ của Thạnh: KPI, hoa hồng, bảng lương gộp về tài khoản chính.
Tài khoản phụ của giám đốc: không tính hoa hồng, không có dòng lương.
Quay lại: downgrade bỏ cột (mất liên kết, số liệu lại tính theo từng tài khoản như cũ).

Revision ID: 0122
Revises: 0121
"""
import sqlalchemy as sa
from alembic import op

revision = '0122'
down_revision = '0121'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('users', sa.Column('main_user_id', sa.Integer(), sa.ForeignKey('users.id', name='fk_users_main_user_id'), nullable=True))
    op.create_check_constraint('ck_users_main_not_self', 'users', 'main_user_id is null or main_user_id <> id')


def downgrade():
    op.drop_constraint('ck_users_main_not_self', 'users', type_='check')
    op.drop_constraint('fk_users_main_user_id', 'users', type_='foreignkey')
    op.drop_column('users', 'main_user_id')
