"""Kiểm quỹ (TUẤN duyệt mẫu 02/12/2026).

Bảng fund_counts lưu mỗi lần kiểm quỹ (số trên sổ, số thực tế, chênh lệch, phiếu chênh lệch đã ghi) và thêm
2 danh mục thu chi "Chênh lệch kiểm quỹ (thừa)" (Thu) và "(thiếu)" (Chi). Không đổi dữ liệu cũ.

Rollback: alembic downgrade 0115. Bảng lịch sử kiểm quỹ bị xóa; phiếu thu/chi chênh lệch đã ghi vẫn còn trong sổ quỹ
(chỉ mất liên kết về lần kiểm). 2 danh mục chỉ bị xóa nếu chưa phiếu nào dùng.

Revision ID: 0116
Revises: 0115
"""
import sqlalchemy as sa
from alembic import op

revision = '0116'
down_revision = '0115'
branch_labels = None
depends_on = None

CATS = (("CL-KIEM-QUY-THUA", "Chênh lệch kiểm quỹ (thừa)", "THU", "chenh lech kiem quy thua cl-kiem-quy-thua"),
        ("CL-KIEM-QUY-THIEU", "Chênh lệch kiểm quỹ (thiếu)", "CHI", "chenh lech kiem quy thieu cl-kiem-quy-thieu"))


def upgrade():
    op.create_table(
        'fund_counts',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('fund_code', sa.String(length=32), nullable=False),
        sa.Column('count_date', sa.Date(), nullable=False),
        sa.Column('book_amount', sa.BigInteger(), nullable=False),
        sa.Column('real_amount', sa.BigInteger(), nullable=False),
        sa.Column('diff', sa.BigInteger(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('counted_by', sa.Integer(), nullable=False),
        sa.Column('counted_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('decided_by', sa.Integer(), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('decide_reason', sa.Text(), nullable=False),
        sa.Column('doc_id', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.CheckConstraint("status in ('KHOP','CHO_DUYET','DA_GHI','TU_CHOI')", name='ck_fund_counts_status'),
        sa.CheckConstraint('real_amount >= 0', name='ck_fund_counts_real'),
        sa.CheckConstraint("(diff = 0) = (status = 'KHOP')", name='ck_fund_counts_match'),
        sa.CheckConstraint("diff = 0 or length(trim(note)) > 0", name='ck_fund_counts_note'),
        sa.CheckConstraint("(status = 'DA_GHI') = (doc_id is not null)", name='ck_fund_counts_doc'),
        sa.ForeignKeyConstraint(['fund_code'], ['funds.code']),
        sa.ForeignKeyConstraint(['counted_by'], ['users.id']),
        sa.ForeignKeyConstraint(['decided_by'], ['users.id']),
        sa.ForeignKeyConstraint(['doc_id'], ['cash_docs.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('uq_fund_counts_pending', 'fund_counts', ['fund_code'], unique=True,
                    postgresql_where=sa.text("status='CHO_DUYET'"))
    op.create_index('ix_fund_counts_fund', 'fund_counts', ['fund_code', 'id'])
    for code, name, direction, search in CATS:
        op.execute(sa.text("insert into cash_categories (code, name, direction, note, pl_kind, pl_group, active, search_text, version) "
                           "values (:c, :n, :d, 'Tạo bởi Kiểm quỹ', 'CHI_PHI', 'Chênh lệch quỹ', true, :s, 1) "
                           "on conflict (code) do nothing").bindparams(c=code, n=name, d=direction, s=search))


def downgrade():
    op.drop_index('ix_fund_counts_fund', table_name='fund_counts')
    op.drop_index('uq_fund_counts_pending', table_name='fund_counts')
    op.drop_table('fund_counts')
    op.execute("delete from cash_categories c where c.code in ('CL-KIEM-QUY-THUA','CL-KIEM-QUY-THIEU') "
               "and not exists (select 1 from cash_docs d where d.category_code = c.code) "
               "and not exists (select 1 from cash_corrections r where r.new_category_code = c.code)")
