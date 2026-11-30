"""Hoa hồng chuyến nhận máy về xưởng / trả máy (TUẤN 30/11/2026).

Nguồn hoa hồng mới NHAN_MAY, TRA_MAY (gắn phiếu dịch vụ đầu của chuyến) và loại quy tắc CHUYEN_MAY
(tiền cố định mỗi chuyến). Chỉ nới ràng buộc và thêm 2 chỉ mục, không đổi dữ liệu cũ.

Rollback: alembic downgrade 0114. Dòng hoa hồng chuyến đã khóa đổi thành Điều chỉnh có ghi chú (giữ nguyên số tiền),
quy tắc Chuyến nhận/trả máy bị xóa.

Revision ID: 0115
Revises: 0114
"""
from alembic import op

revision = '0115'
down_revision = '0114'
branch_labels = None
depends_on = None

KINDS_OLD = "service_kind in ('SUA_TAI_CHO','MANG_VE','BAO_HANH','MUC_DINH_KY','SAN_XUAT','GIAO_DON')"
KINDS_NEW = "service_kind in ('SUA_TAI_CHO','MANG_VE','BAO_HANH','MUC_DINH_KY','SAN_XUAT','GIAO_DON','CHUYEN_MAY')"
SOURCE_OLD = ("(source='DON_BAN' and order_id is not null and ticket_id is null and production_id is null and delivery_id is null)"
    " or (source='PHIEU_DV' and ticket_id is not null and order_id is null and production_id is null and delivery_id is null)"
    " or (source='PHIEU_SX' and production_id is not null and order_id is null and ticket_id is null and delivery_id is null)"
    " or (source='GIAO_DON' and delivery_id is not null and order_id is null and ticket_id is null and production_id is null)"
    " or (source='DIEU_CHINH' and order_id is null and ticket_id is null and production_id is null and delivery_id is null and length(trim(note))>0)")
SOURCE_NEW = ("(source='DON_BAN' and order_id is not null and ticket_id is null and production_id is null and delivery_id is null)"
    " or (source='PHIEU_DV' and ticket_id is not null and order_id is null and production_id is null and delivery_id is null)"
    " or (source='PHIEU_SX' and production_id is not null and order_id is null and ticket_id is null and delivery_id is null)"
    " or (source='GIAO_DON' and delivery_id is not null and order_id is null and ticket_id is null and production_id is null)"
    " or (source in ('NHAN_MAY','TRA_MAY') and ticket_id is not null and order_id is null and production_id is null and delivery_id is null)"
    " or (source='DIEU_CHINH' and order_id is null and ticket_id is null and production_id is null and delivery_id is null and length(trim(note))>0)")


def upgrade():
    op.drop_constraint('ck_commission_rule_kind', 'commission_rules', type_='check')
    op.create_check_constraint('ck_commission_rule_kind', 'commission_rules', KINDS_NEW)
    op.drop_constraint('ck_commission_line_source', 'commission_lines', type_='check')
    op.create_check_constraint('ck_commission_line_source', 'commission_lines', SOURCE_NEW)
    op.execute("CREATE UNIQUE INDEX uq_commission_line_nhan_may ON commission_lines (month, ticket_id) WHERE source='NHAN_MAY'")
    op.execute("CREATE UNIQUE INDEX uq_commission_line_tra_may ON commission_lines (month, ticket_id) WHERE source='TRA_MAY'")


def downgrade():
    op.execute("alter table commission_lines disable trigger commission_lines_guard")
    op.execute("update commission_lines l set source='DIEU_CHINH', ticket_id=null, rule_id=null, "
               "note=(case when l.source='NHAN_MAY' then 'Chuyến nhận máy ' else 'Chuyến trả máy ' end) || t.number || ' (hạ migration 0115). ' || l.note "
               "from service_tickets t where l.source in ('NHAN_MAY','TRA_MAY') and l.ticket_id=t.id")
    op.execute("alter table commission_lines enable trigger commission_lines_guard")
    op.drop_index('uq_commission_line_tra_may', table_name='commission_lines')
    op.drop_index('uq_commission_line_nhan_may', table_name='commission_lines')
    op.drop_constraint('ck_commission_line_source', 'commission_lines', type_='check')
    op.create_check_constraint('ck_commission_line_source', 'commission_lines', SOURCE_OLD)
    op.execute("alter table commission_rules disable trigger commission_rules_guard")
    op.execute("delete from commission_rules where service_kind='CHUYEN_MAY'")
    op.execute("alter table commission_rules enable trigger commission_rules_guard")
    op.drop_constraint('ck_commission_rule_kind', 'commission_rules', type_='check')
    op.create_check_constraint('ck_commission_rule_kind', 'commission_rules', KINDS_OLD)
