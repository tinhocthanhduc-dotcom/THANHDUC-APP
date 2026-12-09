"""C2 Sổ quy tắc (TUẤN duyệt mẫu 09/12/2026): /so-quy-tac giám đốc xem hết, /quy-tac-cua-toi mỗi người xem luật vai trò mình.

Chỉ đọc. Luật và nguồn ở app/rulebook.py.
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import rulebook as book
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from ..security import has_role
from . import render, web_user

router = APIRouter()
TABS = (('dang', 'Đang áp dụng'), ('lich-su', 'Lịch sử thay đổi'), ('sap', 'Sắp áp dụng'))


@router.get('/so-quy-tac')
def page(request: Request, tab: str = 'dang', user: User = Depends(web_user), session: Session = Depends(get_session)):
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Bạn không có quyền vào trang này', status=403)
    chapters = book.current(session, user)
    hist = book.history(session, user)
    soon = book.upcoming(session, user)
    counts = {'dang': sum(len(c['rows']) for c in chapters), 'lich-su': len(hist), 'sap': len(soon)}
    tab = tab if tab in counts or tab == 'in' else 'dang'
    tabs = [dict(label=label, href=f'/so-quy-tac?tab={key}', n=counts[key], on=key == tab) for key, label in TABS]
    return render(request, 'so_quy_tac.jinja', tab=tab, tabs=tabs, chapters=chapters, history=hist, upcoming=soon,
                  today=book.today())


@router.get('/quy-tac-cua-toi')
def mine(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return render(request, 'quy_tac_cua_toi.jinja', chapters=book.current(session, user), upcoming=book.upcoming(session, user),
                  director=has_role(user, 'director'))
