"""Trợ lý Zalo: bảng Quyền theo vai trò + người ra lệnh đội AI (TUẤN duyệt 27/12/2026, đợt 2).

- zalo_tro_ly.role_rights (JSONB, mặc định {}): ô bật/tắt theo vai trò. Rỗng = như trước khi có bảng.
- virtual_agent_log.actor_id: người ra lệnh qua Zalo (giám đốc hoặc điều phối), để điều phối chỉ hoàn tác lệnh của mình.
Chỉ thêm cột, không đổi tiền, kho, công nợ.
Quay lại: downgrade về 0139 bỏ hai cột (mất cấu hình bảng quyền, bot về quyền mặc định).

Revision ID: 0140
Revises: 0139
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0140'
down_revision = '0139'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zalo_tro_ly', sa.Column('role_rights', postgresql.JSONB(astext_type=sa.Text()),
                                           server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column('virtual_agent_log', sa.Column('actor_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_virtual_agent_log_actor', 'virtual_agent_log', 'users', ['actor_id'], ['id'])


def downgrade() -> None:
    op.drop_constraint('fk_virtual_agent_log_actor', 'virtual_agent_log', type_='foreignkey')
    op.drop_column('virtual_agent_log', 'actor_id')
    op.drop_column('zalo_tro_ly', 'role_rights')
