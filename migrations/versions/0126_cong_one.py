"""Cổng chỉ đọc /one/v1 cho Office AI ONE (TUẤN 11/12/2026): giờ sửa cuối + bản ghi đã xóa.

- Thêm updated_at (timestamptz not null default now()) cho sales_receipts, customer_opening_debts, service_tickets,
  customer_phones, stock_balances và các bảng tài chính/bổ sung (NCC, đơn mua, phiếu nhập, trả NCC, trả tiền NCC, thu chi,
  chi phí dịch vụ, trả hàng, hoàn tiền, chốt sổ, quỹ, mục thu chi; hoa hồng và bảng lương chỉ thêm dòng nên không thêm). Trigger BEFORE UPDATE đặt now() cho mọi bảng ONE đọc tăng dần, kể cả khi sửa bằng SQL tay.
- Trigger bảng con kéo updated_at của bảng cha: dòng báo giá → báo giá; dòng đơn, lần giao, lần trả, đơn → báo giá gốc;
  Báo thu → đơn / phiếu dịch vụ / nợ đầu kỳ; SĐT khách → khách.
- Bảng one_tombstones (trigger AFTER DELETE / gộp khách / chuyển chạy thử) và one_rate_hits (giới hạn tần suất theo khóa).
- Index (updated_at, id) cho các bảng đọc tăng dần, index lead_ref cho báo giá và đơn.
Không đổi tiền, kho, nợ. Không đụng schema one_export hay role one_reader.
Quay lại: downgrade về 0125 (xóa trigger, 2 bảng mới, các cột updated_at mới thêm và index).

Revision ID: 0126
Revises: 0125
"""
import sqlalchemy as sa
from alembic import op

revision = '0126'
down_revision = '0125'
branch_labels = None
depends_on = None

NEW_COLS = ('sales_receipts', 'customer_opening_debts', 'service_tickets', 'customer_phones', 'stock_balances',
            # Mục Bổ sung + Tài chính
            'suppliers', 'purchase_orders', 'purchase_receipts', 'purchase_returns', 'supplier_payments', 'cash_docs',
            'service_expenses', 'sales_returns', 'sales_refunds', 'day_closings', 'funds', 'cash_categories')
# Hoa hồng và bảng lương có trigger chặn sửa (chỉ thêm dòng): không thêm cột, cổng đọc theo giờ tạo/khóa/duyệt.
# users.updated_at là phiên bản sửa tài khoản (users.py), không gắn trigger.
TOUCHED = ('customers', 'products', 'quotes', 'sales_orders', 'equipment', 'customer_sites', 'contract_quotes',
           'quick_quotes') + NEW_COLS
# (bảng con, cột khóa, bảng cha, cột khóa cha)
PARENTS = (
    ('quote_lines', 'quote_id', 'quotes', 'id'),
    ('sales_order_lines', 'order_id', 'sales_orders', 'id'),
    ('sales_deliveries', 'order_id', 'sales_orders', 'id'),
    ('sales_returns', 'order_id', 'sales_orders', 'id'),
    ('sales_orders', 'quote_id', 'quotes', 'id'),
    ('sales_receipts', 'order_id', 'sales_orders', 'id'),
    ('sales_receipts', 'ticket_id', 'service_tickets', 'id'),
    ('sales_receipts', 'opening_id', 'customer_opening_debts', 'id'),
    ('customer_phones', 'customer_code', 'customers', 'code'),
    ('customer_sites', 'customer_code', 'customers', 'code'),
    ('service_lines', 'ticket_id', 'service_tickets', 'id'),
    ('sales_refunds', 'order_id', 'sales_orders', 'id'),
    ('purchase_order_lines', 'order_id', 'purchase_orders', 'id'),
    ('purchase_receipts', 'order_id', 'purchase_orders', 'id'),
    ('purchase_receipt_lines', 'receipt_id', 'purchase_receipts', 'id'),
    ('purchase_returns', 'order_id', 'purchase_orders', 'id'),
    ('purchase_return_lines', 'return_id', 'purchase_returns', 'id'),
)
# Không kéo khách khi chốt đơn: khóa thêm dòng khách lúc chốt đơn gây deadlock với khóa tồn kho (CI PR #514).
INDEXES = (
    ('ix_customers_updated_at', 'customers', ['updated_at', 'code']),
    ('ix_products_updated_at', 'products', ['updated_at', 'code']),
    ('ix_stock_balances_updated_at', 'stock_balances', ['updated_at']),
    ('ix_service_tickets_updated_at', 'service_tickets', ['updated_at', 'id']),
    ('ix_customer_opening_debts_updated_at', 'customer_opening_debts', ['updated_at', 'id']),
    ('ix_sales_receipts_updated_at', 'sales_receipts', ['updated_at', 'id']),
    ('ix_suppliers_updated_at', 'suppliers', ['updated_at', 'code']),
    ('ix_purchase_orders_updated_at', 'purchase_orders', ['updated_at', 'id']),
    ('ix_supplier_payments_updated_at', 'supplier_payments', ['updated_at', 'id']),
    ('ix_cash_docs_updated_at', 'cash_docs', ['updated_at', 'id']),
    ('ix_service_expenses_updated_at', 'service_expenses', ['updated_at', 'id']),
    ('ix_day_closings_updated_at', 'day_closings', ['updated_at', 'day']),
)


def _trg(parent_child):
    child, col, parent, _ = parent_child
    return f'one_up_{child}_{col}'[:63]


def restore(*tables):
    """Dựng lại phần 0126 của các bảng bị migration cũ xóa rồi tạo lại (chỉ dùng trong test hạ/nâng riêng một migration):
    cột updated_at, index, trigger giờ sửa, trigger kéo bảng cha. Chạy lại nhiều lần không sao."""
    for table in tables:
        if table in NEW_COLS:
            op.execute(f'alter table {table} add column if not exists updated_at timestamptz not null default now()')
        for name, tbl, cols in INDEXES:
            if tbl == table:
                op.execute(f'create index if not exists {name} on {tbl} ({", ".join(cols)})')
        if table in TOUCHED:
            op.execute(f'drop trigger if exists one_touch on {table}')
            op.execute(f'create trigger one_touch before update on {table} for each row execute function one_touch()')
        for p in PARENTS:
            if p[0] == table:
                op.execute(f'drop trigger if exists {_trg(p)} on {table}')
                op.execute(f"create trigger {_trg(p)} after insert or update or delete on {table} for each row "
                           f"execute function one_touch_parent('{p[2]}', '{p[3]}', '{p[1]}')")


def upgrade():
    for table in NEW_COLS:
        op.add_column(table, sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols)
    op.create_index('ix_quotes_lead_ref', 'quotes', ['lead_ref'], postgresql_where=sa.text('lead_ref is not null'))
    op.create_index('ix_sales_orders_lead_ref', 'sales_orders', ['lead_ref'], postgresql_where=sa.text('lead_ref is not null'))

    op.create_table(
        'one_tombstones',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('entity', sa.String(24), nullable=False),
        sa.Column('external_id', sa.String(80), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('reason', sa.String(16), nullable=False),
        sa.Column('merged_into', sa.String(16)),
        sa.CheckConstraint("reason in ('deleted','merged','hidden')", name='ck_one_tombstones_reason'),
    )
    op.create_index('ix_one_tombstones_deleted_at', 'one_tombstones', ['deleted_at', 'id'])
    op.create_table(
        'one_rate_hits',
        sa.Column('key_id', sa.Integer(), sa.ForeignKey('ai_keys.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('win', sa.String(1), primary_key=True),
        sa.Column('started_at', sa.DateTime(timezone=True), primary_key=True),
        sa.Column('hits', sa.Integer(), nullable=False),
    )

    # Giờ sửa: mọi UPDATE (ORM hay SQL tay) có đổi dữ liệu đều đặt now(); UPDATE không đổi gì thì giữ nguyên.
    op.execute("""
        create function one_touch() returns trigger language plpgsql as $$
        begin
            if to_jsonb(new) = to_jsonb(old) then return new; end if;
            new.updated_at := now();
            return new;
        end $$""")
    for table in TOUCHED:
        op.execute(f'create trigger one_touch before update on {table} for each row execute function one_touch()')

    # Bảng con kéo giờ sửa của bảng cha. Điều kiện updated_at < now(): trong một giao dịch chỉ sửa cha một lần.
    op.execute("""
        create function one_touch_parent() returns trigger language plpgsql as $$
        declare
            parent text := tg_argv[0]; pkey text := tg_argv[1]; fkey text := tg_argv[2];
            v_new text; v_old text;
        begin
            if tg_op = 'UPDATE' and to_jsonb(new) = to_jsonb(old) then return null; end if;
            if tg_op <> 'DELETE' then v_new := to_jsonb(new) ->> fkey; end if;
            if tg_op <> 'INSERT' then v_old := to_jsonb(old) ->> fkey; end if;
            if v_new is not null then
                execute format('update %I set updated_at = now() where %I = %L and updated_at < now()', parent, pkey, v_new);
            end if;
            if v_old is not null and v_old is distinct from v_new then
                execute format('update %I set updated_at = now() where %I = %L and updated_at < now()', parent, pkey, v_old);
            end if;
            return null;
        end $$""")
    for p in PARENTS:
        child, col, parent, pkey = p
        op.execute(f"create trigger {_trg(p)} after insert or update or delete on {child} for each row "
                   f"execute function one_touch_parent('{parent}', '{pkey}', '{col}')")

    # Bản ghi bị xóa hoặc ẩn khỏi cổng ONE. Khách/hàng chạy thử chưa từng ra ngoài thì không ghi.
    op.execute("""
        create function one_tomb_customer() returns trigger language plpgsql as $$
        begin
            if tg_op = 'DELETE' then
                if not old.is_test and old.status <> 'DA_GOP' then
                    insert into one_tombstones (entity, external_id, reason) values ('customer', old.code, 'deleted');
                end if;
            elsif not old.is_test and old.status <> 'DA_GOP' then
                if new.status = 'DA_GOP' then
                    insert into one_tombstones (entity, external_id, reason, merged_into) values ('customer', old.code, 'merged', new.merged_into);
                elsif new.is_test then
                    insert into one_tombstones (entity, external_id, reason) values ('customer', old.code, 'hidden');
                end if;
            end if;
            return null;
        end $$""")
    op.execute('create trigger one_tomb after update of status, is_test or delete on customers '
               'for each row execute function one_tomb_customer()')
    op.execute("""
        create function one_tomb_product() returns trigger language plpgsql as $$
        begin
            if old.is_test or old.code = 'MAY-CU-CARE' then return null; end if;
            if tg_op = 'DELETE' then
                insert into one_tombstones (entity, external_id, reason) values ('product', old.code, 'deleted');
            elsif new.is_test then
                insert into one_tombstones (entity, external_id, reason) values ('product', old.code, 'hidden');
            end if;
            return null;
        end $$""")
    op.execute('create trigger one_tomb after update of is_test or delete on products '
               'for each row execute function one_tomb_product()')
    # Chứng từ xóa cứng (thực tế chỉ nợ đầu kỳ; các bảng khác chỉ khi dọn dữ liệu chạy thử, lúc đó trigger được tắt).
    op.execute("""
        create function one_tomb_doc() returns trigger language plpgsql as $$
        declare ext text := tg_argv[1] || (to_jsonb(old) ->> tg_argv[2]); cust text := to_jsonb(old) ->> 'customer_code';
        begin
            if cust is not null and exists (select 1 from customers c where c.code = cust and c.is_test) then return null; end if;
            insert into one_tombstones (entity, external_id, reason) values (tg_argv[0], ext, 'deleted');
            return null;
        end $$""")
    for table, entity, prefix, col in (('customer_opening_debts', 'receivable', 'DK-', 'number'),
                                       ('quotes', 'quote', '', 'id'), ('sales_orders', 'order', '', 'id'),
                                       ('service_tickets', 'service_ticket', '', 'id'), ('sales_receipts', 'receipt', '', 'id')):
        op.execute(f"create trigger one_tomb after delete on {table} for each row "
                   f"execute function one_tomb_doc('{entity}', '{prefix}', '{col}')")


def downgrade():
    for table in ('customers', 'products', 'customer_opening_debts', 'quotes', 'sales_orders', 'service_tickets', 'sales_receipts'):
        op.execute(f'drop trigger if exists one_tomb on {table}')
    for p in PARENTS:
        op.execute(f'drop trigger if exists {_trg(p)} on {p[0]}')
    for table in TOUCHED:
        op.execute(f'drop trigger if exists one_touch on {table}')
    for fn in ('one_tomb_doc', 'one_tomb_product', 'one_tomb_customer', 'one_touch_parent', 'one_touch'):
        op.execute(f'drop function if exists {fn}()')
    op.drop_table('one_rate_hits')
    op.drop_index('ix_one_tombstones_deleted_at', table_name='one_tombstones')
    op.drop_table('one_tombstones')
    op.drop_index('ix_sales_orders_lead_ref', table_name='sales_orders')
    op.drop_index('ix_quotes_lead_ref', table_name='quotes')
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
    for table in NEW_COLS:
        op.drop_column(table, 'updated_at')
