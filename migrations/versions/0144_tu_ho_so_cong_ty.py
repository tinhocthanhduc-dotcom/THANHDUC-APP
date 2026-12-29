"""Tủ hồ sơ công ty (TUẤN duyệt thiết kế 29/12/2026): 3 bảng mới + 9 tủ gốc 01–09.

Chỉ thêm bảng, không đụng bảng cũ, tiền, kho, công nợ. Tệp nằm ở files_dir/ho-so-cong-ty/, không vào database.
Quay lại: downgrade về 0143 xóa 3 bảng (mất danh mục hồ sơ đã nhập); tệp trong thư mục ho-so-cong-ty/ vẫn còn.

Revision ID: 0144
Revises: 0143
"""
from alembic import op
import sqlalchemy as sa


revision = '0144'
down_revision = '0143'
branch_labels = None
depends_on = None

FOLDERS = (
    ('01', 'Pháp lý doanh nghiệp', 'gd_kt'),
    ('02', 'Hợp đồng', 'gd_kt'),
    ('03', 'Kế toán - Thuế', 'gd_kt'),
    ('04', 'Nhân sự - Tiền lương', 'gd_kt'),
    ('05', 'Bảo hiểm', 'gd_kt'),
    ('06', 'Ngân hàng', 'gd_kt'),
    ('07', 'Thanh tra - Kiểm tra', 'gd_only'),
    ('08', 'Sao lưu dữ liệu', 'gd_only'),
    ('09', 'Thông báo - Biểu mẫu', 'all_staff'),
)


def upgrade() -> None:
    op.create_table('company_doc_folders',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=8), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('parent_id', sa.Integer(), nullable=True),
    sa.Column('default_access', sa.String(length=12), server_default='gd_kt', nullable=False),
    sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint("default_access in ('gd_only','gd_kt','all_staff')", name='ck_company_doc_folders_access'),
    sa.ForeignKeyConstraint(['parent_id'], ['company_doc_folders.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code')
    )
    op.create_table('company_documents',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('folder_id', sa.Integer(), nullable=False),
    sa.Column('doc_code', sa.String(length=64), server_default='', nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('partner_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('issued_date', sa.Date(), nullable=True),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('remind_before_days', sa.Integer(), server_default='30', nullable=False),
    sa.Column('access_override', sa.String(length=12), server_default='inherit', nullable=False),
    sa.Column('tags', sa.Text(), server_default='', nullable=False),
    sa.Column('note', sa.Text(), server_default='', nullable=False),
    sa.Column('search_text', sa.Text(), server_default='', nullable=False),
    sa.Column('status', sa.String(length=12), server_default='DANG_DUNG', nullable=False),
    sa.Column('is_test', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_by', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('archived_by', sa.Integer(), nullable=True),
    sa.Column('archive_reason', sa.Text(), server_default='', nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.CheckConstraint("access_override in ('inherit','gd_only','gd_kt','all_staff')", name='ck_company_documents_access'),
    sa.CheckConstraint("status <> 'LUU_TRU' or (archived_at is not null and archive_reason <> '')", name='ck_company_documents_archived'),
    sa.CheckConstraint("status in ('DANG_DUNG','LUU_TRU')", name='ck_company_documents_status'),
    sa.CheckConstraint('remind_before_days between 0 and 365', name='ck_company_documents_remind'),
    sa.ForeignKeyConstraint(['archived_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['folder_id'], ['company_doc_folders.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_company_documents_expiry', 'company_documents', ['expiry_date'], unique=False)
    op.create_index('ix_company_documents_folder', 'company_documents', ['folder_id', 'status'], unique=False)
    op.create_table('company_document_files',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=False),
    sa.Column('file_role', sa.String(length=16), nullable=False),
    sa.Column('file_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('original_name', sa.String(length=255), nullable=False),
    sa.Column('storage_rel_path', sa.String(length=255), nullable=False),
    sa.Column('mime_type', sa.String(length=100), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('is_current', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('uploaded_by', sa.Integer(), nullable=False),
    sa.Column('uploaded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("file_role in ('preview_pdf','source_doc','attachment')", name='ck_company_document_files_role'),
    sa.CheckConstraint('file_version >= 1', name='ck_company_document_files_version'),
    sa.CheckConstraint('size_bytes > 0', name='ck_company_document_files_size'),
    sa.ForeignKeyConstraint(['document_id'], ['company_documents.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('storage_rel_path')
    )
    op.create_index('ix_company_document_files_doc', 'company_document_files', ['document_id', 'file_role', 'is_current'], unique=False)
    op.create_index('uq_company_document_files_current', 'company_document_files', ['document_id', 'file_role'], unique=True,
                    postgresql_where=sa.text("is_current and file_role <> 'attachment'"))
    folders = sa.table('company_doc_folders', sa.column('code', sa.String), sa.column('name', sa.String),
                       sa.column('default_access', sa.String), sa.column('sort_order', sa.Integer))
    op.bulk_insert(folders, [dict(code=code, name=name, default_access=access, sort_order=i) for i, (code, name, access) in enumerate(FOLDERS, 1)])


def downgrade() -> None:
    op.drop_index('uq_company_document_files_current', table_name='company_document_files')
    op.drop_index('ix_company_document_files_doc', table_name='company_document_files')
    op.drop_table('company_document_files')
    op.drop_index('ix_company_documents_folder', table_name='company_documents')
    op.drop_index('ix_company_documents_expiry', table_name='company_documents')
    op.drop_table('company_documents')
    op.drop_table('company_doc_folders')
