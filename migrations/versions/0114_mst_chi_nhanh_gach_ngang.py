"""MST chi nhánh lưu đúng mẫu thuế 10 số - 3 số (0303883266-007).

Trước đây app bỏ gạch ngang và lưu 13 số liền (0303883266007). Cột tax_code của khách và nhà cung cấp
nới từ 13 lên 14 ký tự; MST 13 số cũ đổi sang mẫu có gạch. search_text giữ thêm bản 13 số liền để gõ liền vẫn tìm ra.

Rollback: alembic downgrade 0113 (bỏ gạch, trả cột về 13 ký tự).

Revision ID: 0114
Revises: 0113
"""
from alembic import op
import sqlalchemy as sa

revision = '0114'
down_revision = '0113'
branch_labels = None
depends_on = None

TABLES = ('customers', 'suppliers')


def upgrade():
    for t in TABLES:
        op.alter_column(t, 'tax_code', type_=sa.String(14), existing_type=sa.String(13), existing_nullable=False)
        op.execute(f"""
            update {t}
               set search_text = search_text || ' ' || substr(tax_code, 1, 10) || '-' || substr(tax_code, 11, 3),
                   tax_code = substr(tax_code, 1, 10) || '-' || substr(tax_code, 11, 3)
             where tax_code ~ '^[0-9]{{13}}$'
        """)


def downgrade():
    for t in TABLES:
        op.execute(f"update {t} set tax_code = replace(tax_code, '-', '') where tax_code ~ '^[0-9]{{10}}-[0-9]{{3}}$'")
        op.alter_column(t, 'tax_code', type_=sa.String(13), existing_type=sa.String(14), existing_nullable=False)
