"""B7 Dọn khách (TUẤN duyệt mẫu 09/12/2026): bảng customer_not_duplicates.

Ghi các cặp khách giám đốc/kinh doanh đã xếp "Không phải trùng" để nhóm gợi ý gộp không hiện lại.
Nút Gộp khách không cần cột mới (dùng customers.status DA_GOP + merged_into có sẵn).
Quay lại: downgrade xóa bảng (các nhóm đã xếp "không trùng" sẽ hiện lại trong tab Dọn khách; không mất dữ liệu nghiệp vụ).

Revision ID: 0123
Revises: 0122
"""
import sqlalchemy as sa
from alembic import op

revision = '0123'
down_revision = '0122'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'customer_not_duplicates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code_a', sa.String(16), sa.ForeignKey('customers.code', name='fk_customer_not_duplicates_a'), nullable=False),
        sa.Column('code_b', sa.String(16), sa.ForeignKey('customers.code', name='fk_customer_not_duplicates_b'), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', name='fk_customer_not_duplicates_user'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('code_a', 'code_b', name='uq_customer_not_duplicates_pair'),
        sa.CheckConstraint('code_a < code_b', name='ck_customer_not_duplicates_order'),
    )


def downgrade():
    op.drop_table('customer_not_duplicates')
