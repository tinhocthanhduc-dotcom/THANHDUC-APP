"""Hộp thư khách đợt 1, chỉ Zalo (TUẤN duyệt 05/12/2026).

- zalo_chats: ai_hold, ai_paused_until, ai_pause_reason, ai_paused_by (người đang xử lý thì máy dừng tự trả lời),
  opt_out_at (khách nhắn ngừng nhận tin).
- zalo_tro_ly: auto_tro_ly_khach, auto_ngung_nhan, auto_chuyen_nguoi (mặc định TAT), pause_hours (mặc định 24).
  auto_tro_ly_khach của dòng đang có = TU_GUI khi Trợ lý Zalo và Bot tự trả lời đều đang bật, còn lại TAT.
  Đổi mặc định của các cột auto_* sang TAT cho cài đặt mới; KHÔNG đổi lựa chọn đang lưu.
- Bảng zalo_auto_actions: nhật ký cổng tự trả lời, khóa duy nhất `key` chống xử lý trùng.

Rollback: alembic downgrade 0118. Mất nhật ký cổng tự trả lời, trạng thái dừng/ngừng nhận của hội thoại và 3 công tắc mới;
mặc định auto_* về như cũ. Tin Zalo, khách, đơn, phiếu không bị ảnh hưởng.

Revision ID: 0119
Revises: 0118
"""
import sqlalchemy as sa
from alembic import op

revision = '0119'
down_revision = '0118'
branch_labels = None
depends_on = None

OLD_DEFAULTS = dict(auto_ngoai_gio='TU_GUI', auto_tinh_trang='TU_GUI', auto_hoi_gia='CHO_DUYET', auto_bao_hong='TU_GUI', auto_nguoi_la='TU_GUI')
NEW_SWITCHES = ('auto_tro_ly_khach', 'auto_ngung_nhan', 'auto_chuyen_nguoi')


def upgrade():
    op.add_column('zalo_chats', sa.Column('ai_hold', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('zalo_chats', sa.Column('ai_paused_until', sa.DateTime(timezone=True), nullable=True))
    op.add_column('zalo_chats', sa.Column('ai_pause_reason', sa.String(length=200), server_default='', nullable=False))
    op.add_column('zalo_chats', sa.Column('ai_paused_by', sa.Integer(), nullable=True))
    op.add_column('zalo_chats', sa.Column('opt_out_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key('zalo_chats_ai_paused_by_fkey', 'zalo_chats', 'users', ['ai_paused_by'], ['id'])

    for col in NEW_SWITCHES:
        op.add_column('zalo_tro_ly', sa.Column(col, sa.String(length=9), server_default='TAT', nullable=False))
        op.create_check_constraint(f'ck_zalo_tro_ly_{col}', 'zalo_tro_ly', f"{col} in ('TU_GUI','TAT')")
    op.add_column('zalo_tro_ly', sa.Column('pause_hours', sa.Integer(), server_default='24', nullable=False))
    op.create_check_constraint('ck_zalo_tro_ly_pause_hours', 'zalo_tro_ly', 'pause_hours between 1 and 168')
    op.execute("UPDATE zalo_tro_ly SET auto_tro_ly_khach = 'TU_GUI' WHERE enabled AND auto_on")
    for col in OLD_DEFAULTS:
        op.alter_column('zalo_tro_ly', col, server_default='TAT')

    op.create_table(
        'zalo_auto_actions',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('chat_pk', sa.Integer(), nullable=False),
        sa.Column('message_id', sa.BigInteger(), nullable=True),
        sa.Column('task', sa.String(length=32), nullable=False),
        sa.Column('decision', sa.String(length=12), nullable=False),
        sa.Column('reason', sa.String(length=300), server_default='', nullable=False),
        sa.Column('key', sa.String(length=80), nullable=True),
        sa.Column('sent_message_id', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("decision in ('GUI','CHO_DUYET','BO_QUA','CHUYEN_NGUOI','NGUNG_NHAN','NHAN_LAI','LOI')",
                           name='ck_zalo_auto_actions_decision'),
        sa.ForeignKeyConstraint(['chat_pk'], ['zalo_chats.id']),
        sa.ForeignKeyConstraint(['message_id'], ['zalo_messages.id']),
        sa.ForeignKeyConstraint(['sent_message_id'], ['zalo_messages.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key', name='uq_zalo_auto_actions_key'),
    )
    op.create_index('ix_zalo_auto_actions_chat', 'zalo_auto_actions', ['chat_pk', 'id'])
    op.create_index('ix_zalo_auto_actions_at', 'zalo_auto_actions', ['created_at'])


def downgrade():
    op.drop_index('ix_zalo_auto_actions_at', table_name='zalo_auto_actions')
    op.drop_index('ix_zalo_auto_actions_chat', table_name='zalo_auto_actions')
    op.drop_table('zalo_auto_actions')
    for col, value in OLD_DEFAULTS.items():
        op.alter_column('zalo_tro_ly', col, server_default=value)
    op.drop_constraint('ck_zalo_tro_ly_pause_hours', 'zalo_tro_ly', type_='check')
    op.drop_column('zalo_tro_ly', 'pause_hours')
    for col in reversed(NEW_SWITCHES):
        op.drop_constraint(f'ck_zalo_tro_ly_{col}', 'zalo_tro_ly', type_='check')
        op.drop_column('zalo_tro_ly', col)
    op.drop_constraint('zalo_chats_ai_paused_by_fkey', 'zalo_chats', type_='foreignkey')
    op.drop_column('zalo_chats', 'opt_out_at')
    op.drop_column('zalo_chats', 'ai_paused_by')
    op.drop_column('zalo_chats', 'ai_pause_reason')
    op.drop_column('zalo_chats', 'ai_paused_until')
    op.drop_column('zalo_chats', 'ai_hold')
