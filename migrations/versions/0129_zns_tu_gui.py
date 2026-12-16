"""ZNS tự gửi theo sự kiện (TUẤN 16/12/2026): xác nhận đơn hàng, báo sửa xong, hỏi thăm sau sửa.

zalo_oa_config thêm 2 Template ID (đơn hàng, sửa xong), công tắc từng mẫu (*_since: lúc bật, trống = tắt), giới hạn tin/ngày,
lý do dừng tự gửi, số tiền ví đã nạp. zns_messages cho phép tin không thuộc đợt (batch_id trống) với kind + order_id, thêm price
(phí tin đã gửi). Mỗi đơn/phiếu tối đa một tin mỗi loại (chỉ mục duy nhất). Không đổi tiền, kho, nợ.
Quay lại: downgrade về 0128 xóa nhật ký tin tự gửi (tin đã gửi vẫn ở phía Zalo) rồi bỏ các cột.

Revision ID: 0129
Revises: 0128
"""
import sqlalchemy as sa
from alembic import op

revision = '0129'
down_revision = '0128'
branch_labels = None
depends_on = None

KINDS = "kind in ('DON_HANG', 'SUA_XONG', 'HOI_THAM')"


def upgrade() -> None:
    for name, col in (('template_don_hang', sa.Column('template_don_hang', sa.String(20), nullable=False, server_default='')),
                      ('template_sua_xong', sa.Column('template_sua_xong', sa.String(20), nullable=False, server_default='')),
                      ('auto_don_hang_since', sa.Column('auto_don_hang_since', sa.DateTime(timezone=True))),
                      ('auto_sua_xong_since', sa.Column('auto_sua_xong_since', sa.DateTime(timezone=True))),
                      ('auto_hoi_tham_since', sa.Column('auto_hoi_tham_since', sa.DateTime(timezone=True))),
                      ('auto_daily_max', sa.Column('auto_daily_max', sa.Integer(), nullable=False, server_default='50')),
                      ('auto_paused', sa.Column('auto_paused', sa.Text(), nullable=False, server_default='')),
                      ('wallet_amount', sa.Column('wallet_amount', sa.BigInteger(), nullable=False, server_default='0')),
                      ('wallet_since', sa.Column('wallet_since', sa.DateTime(timezone=True)))):
        op.add_column('zalo_oa_config', col)
    op.alter_column('zns_messages', 'batch_id', existing_type=sa.BigInteger(), nullable=True)
    op.add_column('zns_messages', sa.Column('kind', sa.String(10)))
    op.add_column('zns_messages', sa.Column('order_id', sa.BigInteger(), sa.ForeignKey('sales_orders.id')))
    op.add_column('zns_messages', sa.Column('price', sa.Integer(), nullable=False, server_default='0'))
    op.create_check_constraint('ck_zns_messages_batch_or_kind', 'zns_messages', '(batch_id is not null) or (kind is not null)')
    op.create_check_constraint('ck_zns_messages_kind', 'zns_messages', 'kind is null or ' + KINDS)
    op.create_index('uq_zns_auto_order', 'zns_messages', ['kind', 'order_id'], unique=True,
                    postgresql_where=sa.text('batch_id is null and order_id is not null'))
    op.create_index('uq_zns_auto_ticket', 'zns_messages', ['kind', 'ticket_id'], unique=True,
                    postgresql_where=sa.text('batch_id is null and ticket_id is not null'))
    op.create_index('ix_zns_auto_queue', 'zns_messages', ['status', 'id'], postgresql_where=sa.text('batch_id is null'))
    # 3 mẫu Zalo đã duyệt 16/12/2026 (app Thanh Duc Marketing): điền sẵn Template ID nếu ô còn trống. Công tắc vẫn tắt.
    op.execute("insert into zalo_oa_config (id) values (1) on conflict (id) do nothing")
    op.execute("update zalo_oa_config set template_don_hang = '684279', template_sua_xong = '684280' where id = 1")
    op.execute("update zalo_oa_config set template_hoi_tham = '684281' where id = 1 and template_hoi_tham = ''")
    # Tin hỏi thăm đã gửi theo đợt: ghi phí 800đ cho nhật ký phí.
    op.execute("update zns_messages m set price = 800 from zns_batches b where b.id = m.batch_id and b.kind = 'HOI_THAM' and m.status = 'DA_GUI'")


def downgrade() -> None:
    op.execute('delete from zns_messages where batch_id is null')
    op.drop_index('ix_zns_auto_queue', table_name='zns_messages')
    op.drop_index('uq_zns_auto_ticket', table_name='zns_messages')
    op.drop_index('uq_zns_auto_order', table_name='zns_messages')
    op.drop_constraint('ck_zns_messages_kind', 'zns_messages', type_='check')
    op.drop_constraint('ck_zns_messages_batch_or_kind', 'zns_messages', type_='check')
    op.drop_column('zns_messages', 'price')
    op.drop_column('zns_messages', 'order_id')
    op.drop_column('zns_messages', 'kind')
    op.alter_column('zns_messages', 'batch_id', existing_type=sa.BigInteger(), nullable=False)
    for name in ('wallet_since', 'wallet_amount', 'auto_paused', 'auto_daily_max', 'auto_hoi_tham_since', 'auto_sua_xong_since',
                 'auto_don_hang_since', 'template_sua_xong', 'template_don_hang'):
        op.drop_column('zalo_oa_config', name)
