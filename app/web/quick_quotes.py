"""Báo giá nhanh (TUẤN duyệt mẫu B1 14/11/2026): Dịch vụ › Hỏi giá sửa. Khách hỏi giá khi chưa gửi máy."""
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import price_book as pb
from .. import quick_quotes as qq
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, QuickQuote, ServiceTicket, User
from ..security import has_role
from ..service_counter import ROLES as COUNTER_ROLES
from ..service_tickets import CREATORS
from . import checked_form, hubs, nav, paging, picked, render, web_user

router = APIRouter(include_in_schema=False)
public_router = APIRouter(include_in_schema=False)


class _Prefixed:
    """Ô của một máy trên form: m{i}_model, m{i}_ht, m{i}_cap... đọc như form một máy (bản 3 đợt 2)."""

    def __init__(self, src, prefix):
        self.src, self.prefix = src, prefix

    def get(self, key, default=None):
        return self.src.get(self.prefix + key, default)

    def getlist(self, key):
        return self.src.getlist(self.prefix + key)

    def keys(self):
        return [k[len(self.prefix):] for k in self.src.keys() if k.startswith(self.prefix)]

    def __contains__(self, key):
        return (self.prefix + key) in self.src


def _machine(src, i: int) -> dict:
    get = src.get
    ht = [str(v)[:200] for v in src.getlist('ht')]
    # Hiện tượng gõ tay (TUẤN 22/12/2026): tách theo ; , hoặc xuống dòng, bỏ trùng với ô đã bấm.
    for t in re.split(r'[;,\n]', str(get('ht_khac', '') or '')[:400]):
        t = ' '.join(t.split())[:200]
        if t and t.lower() not in [h.lower() for h in ht]:
            ht.append(t)
    return dict(i=i, p=f'm{i}_', model=str(get('model', '') or '')[:160], ht=ht[:qq.MAX_SYMPTOMS],
                sl=min(max(qq._int(get('sl')) or 1, 1), qq.MAX_QTY), options=qq.parse_options(src))


def _params(src) -> dict:
    get = src.get
    idx = sorted({int(k[1:-6]) for k in src.keys() if re.fullmatch(r'm\d{1,2}_model', k)})[:qq.MAX_MACHINES]
    machines = [_machine(_Prefixed(src, f'm{i}_'), i) for i in idx] if idx else [_machine(src, 0)]
    return dict(model=machines[0]['model'], ht=machines[0]['ht'], machines=machines,
                noi=str(get('noi', '') or 'CUA_HANG'), khach=str(get('khach', '') or '')[:16], lien_he=str(get('lien_he', '') or '')[:200],
                ghi_chu=str(get('ghi_chu', '') or '')[:2000], ghi_chu_in=str(get('ghi_chu_in', '') or '')[:qq.MAX_PRINT_NOTE + 200],
                text_edited='1' if str(get('text_edited', '')) == '1' else '', text=str(get('text', '') or '')[:4000],
                options=qq.parse_options(src))


def _core_machines(d) -> list[dict]:
    return [dict(model=m['model'], symptoms=m['ht'], qty=m['sl'], options=m['options']) for m in d['machines']]


def _no_fee_price(edits):
    return dict(edits, fees={k: dict(v, price=None) for k, v in (edits.get('fees') or {}).items()})


def _preview(session, d, user=None):
    """Xem trước: hạng mục ngoài bảng giá đang nhập dở (thiếu giá) thì chưa tính, báo khi lưu.
    Người không phải giám đốc: bỏ giá ô và giá phụ phí gửi lên (giá lấy đúng bảng giá)."""
    director = qq.is_director(user)
    machines, safe = [], []
    for m in d['machines']:
        opts = m['options'] or {}
        customs = []
        for c in opts.get('customs') or []:
            try:
                qq.check_customs([c])
                customs.append(c)
            except BusinessError:
                pass
        edits = dict(opts.get('edits') or {})
        if not director:
            edits = _no_fee_price(edits)
        o = dict(opts, customs=customs, overrides=opts.get('overrides') if director else {}, edits=edits)
        machines.append(dict(model=m['model'], symptoms=m['ht'], qty=m['sl'], options=o))
        safe_edits = dict(_no_fee_price(edits), lines={k: dict(v, bh=None) for k, v in (edits.get('lines') or {}).items()})
        safe.append(dict(model=m['model'], symptoms=m['ht'], qty=m['sl'], options=dict(o, overrides={}, edits=safe_edits)))
    shared = dict((d.get('options') or {}).get('edits') or {})
    if not director:
        shared = _no_fee_price(shared)
    try:
        q = qq.compute_quote(session, machines, d['noi'], shared)
    except BusinessError:
        q = qq.compute_quote(session, safe, d['noi'], _no_fee_price(shared))
    q['multi'] = qq.is_multi(machines)
    q['single'] = qq.single_result(q)
    mode = (d.get('options') or {}).get('mode', 'KHOANG')
    note = str(d.get('ghi_chu_in') or '').strip()[:qq.MAX_PRINT_NOTE]
    ready = all(r['symptoms'] for r in q['machines'])
    mrows = [(m, r, qq.symptom_names(session, r['model'])) for m, r in zip(d['machines'], q['machines'])]
    return dict(q=q, r=q['single'], mrows=mrows, text=qq.quote_text(q, mode, '', note) if ready else '', mode=mode, modes=qq.MODES,
                director=director, level_keys=qq.LEVEL_KEYS, blank_chips=qq.symptom_names(session, None),
                level_short=qq.LEVEL_SHORT, level_hint=qq.LEVEL_HINT, max_custom=qq.MAX_CUSTOM, max_machines=qq.MAX_MACHINES,
                range_text=qq.range_text, levels_text=qq.levels_text, money=qq.money)


def _can_convert(user):
    return dict(nhan=has_role(user, *COUNTER_ROLES), hen=has_role(user, *CREATORS) and nav.allowed(user, '/dich-vu'))  # kinh doanh chỉ nhận Mực định kỳ


def _compose(request, session, user, d, error='', error_code='', status=200, row=None):
    customer = session.get(Customer, d['khach']) if d['khach'] else None
    ctx = _preview(session, d, user)
    if d['text_edited']:
        ctx['text'] = d['text']
    linked = bool(customer and qq.linked_chat(session, customer.code))
    return render(request, 'hoi_gia_moi.jinja', d=d, customer=customer, linked=linked, places=qq.PLACES,
                  open_quotes=qq.open_repair_quotes(session, customer.code) if customer and not row else [],
                  model_names=[m.name for m in pb.models(session) if m.active], conv=_can_convert(user),
                  row=row, error=error, error_code=error_code, status=status, **ctx)


@router.get('/hoi-gia')
def listing(request: Request, view: str = 'cho', q: str = '', trang: str = '', so: str = '', user: User = Depends(web_user),
            session: Session = Depends(get_session)):
    qq.require(user)
    view = view if view in qq.VIEWS else 'cho'
    rows = qq.rows(session, user, view, q[:200])
    counts = qq.counts(session)
    query = dict(view=view, q=q[:200])
    page, shown = paging.slice_rows(rows, trang, so, query)
    link = paging.linker('/hoi-gia', query)
    tickets = {t.id: t for t in session.query(ServiceTicket).filter(ServiceTicket.id.in_([r.ticket_id for r in shown if r.ticket_id]))} \
        if any(r.ticket_id for r in shown) else {}
    return render(request, 'hoi_gia_ds.jinja', director=qq.is_director(user), rows=shown, p=page, q=q[:200], view=view, names=qq.customer_names(session, shown),
                  statuses=qq.STATUSES, tickets=tickets, range_text=qq.range_text, hub=hubs.quotes(session, user, '/hoi-gia'),
                  tabs=[dict(label=label, n=counts[k], on=k == view, href=link(view=k)) for k, (label, _) in qq.VIEWS.items()])


@router.get('/hoi-gia/moi')
def new(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    qq.require(user)
    return _compose(request, session, user, _params(request.query_params))


@router.get('/hoi-gia/xem-truoc')
def preview(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    qq.require(user)
    d = _params(request.query_params)
    return render(request, 'hoi_gia_ket_qua.jinja', d=d, **_preview(session, d, user))


@router.get('/hoi-gia/tim-khach')
def pick_customer(request: Request, q: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import customers as customer_svc
    qq.require(user)
    rows = [c for c in customer_svc.search(session, q[:200]) if c.status == 'DANG_DUNG'] if q.strip() else []
    return render(request, 'dich_vu_chon_khach.jinja', rows=rows, customer_cards=picked.customer_cards(session, user, rows))


@router.get('/hoi-gia/bao-gia-dang-cho')
def open_quotes(request: Request, khach: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Đợt 3 rà soát: chọn khách xong thì nhắc nếu khách đang có báo giá sửa chờ trả lời."""
    qq.require(user)
    return render(request, '_hoi_gia_dang_cho.jinja', open_quotes=qq.open_repair_quotes(session, khach[:16]))


def _next(row, nxt):
    if nxt == 'nhan':
        return f'/quay-sua/nhan?hg={row.id}'
    if nxt == 'hen':
        return f'/dich-vu/moi?hg={row.id}'
    return f'/hoi-gia/{row.id}?da_luu=1' + ('&chep=1' if nxt == 'copy' else '')


@router.post('/hoi-gia/luu')
def create(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    d = _params(form)
    nxt = str(form.get('next', ''))
    try:
        row = qq.create(session, user, machines=_core_machines(d), place=d['noi'], customer_code=d['khach'],
                        contact=d['lien_he'], note=d['ghi_chu'], text=d['text'] if d['text_edited'] else None, options=d['options'],
                        print_note=d['ghi_chu_in'])
        if nxt == 'copy':
            row = qq.mark_sent(session, user, row.id)
        elif nxt == 'bot':
            try:
                row = qq.send_bot(session, user, row.id)
            except BusinessError as exc:
                session.rollback()
                return RedirectResponse(f'/hoi-gia/{row.id}?loi_gui={exc.code}', status_code=303)
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403 and exc.code == 'FORBIDDEN':
            raise
        return _compose(request, session, user, d, exc.message, exc.code, exc.status)
    return RedirectResponse(_next(row, nxt), status_code=303)


@router.get('/hoi-gia/mau')
def template_page(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Mẫu báo giá chung (bản 3 đợt 2, chỉ giám đốc): tiêu đề, giải thích cấp, điều khoản, hiệu lực."""
    if not qq.is_director(user):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc sửa mẫu báo giá.', status=403)
    return _template_page(request, session, qq.template(session), saved=request.query_params.get('da_luu') == '1')


def _template_page(request, session, tpl, error='', error_code='', status=200, saved=False):
    latest = session.scalars(select(QuickQuote).order_by(QuickQuote.id.desc()).limit(1)).first()
    return render(request, 'hoi_gia_mau.jinja', tpl=tpl, level_keys=qq.LEVEL_KEYS, level_short=qq.LEVEL_SHORT, level_hint=qq.LEVEL_HINT,
                  max_terms=qq.MAX_TERMS, latest=latest, saved=saved, error=error, error_code=error_code, status=status)


@router.post('/hoi-gia/mau')
def save_template(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    try:
        qq.save_template(session, user, form)
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return _template_page(request, session, qq.template(session), exc.message, exc.code, exc.status)
    return RedirectResponse('/hoi-gia/mau?da_luu=1', status_code=303)


@router.get('/hoi-gia/{qid}/sua')
def edit(request: Request, qid: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    row = qq.load(session, user, qid)
    if row.status not in qq.OPEN:
        return RedirectResponse(f'/hoi-gia/{qid}', status_code=303)
    d = qq.from_row(row)
    for i, m in enumerate(d['machines']):
        m.update(i=i, p=f'm{i}_')
    return _compose(request, session, user, d, row=row)


@router.post('/hoi-gia/{qid}/sua')
def save_edit(request: Request, qid: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    row = qq.load(session, user, qid)
    d = _params(form)
    try:
        qq.update(session, user, qid, machines=_core_machines(d), place=d['noi'], customer_code=d['khach'],
                  contact=d['lien_he'], note=d['ghi_chu'], text=d['text'] if d['text_edited'] else None, options=d['options'],
                  print_note=d['ghi_chu_in'])
    except BusinessError as exc:
        session.rollback()
        if exc.status == 404 or exc.code == 'FORBIDDEN':
            raise
        return _compose(request, session, user, d, exc.message, exc.code, exc.status, row=session.get(type(row), qid))
    return RedirectResponse(f'/hoi-gia/{qid}?da_luu=1', status_code=303)


def _vat_rate():
    from ..config import DEFAULT_VAT_RATE
    return DEFAULT_VAT_RATE


def _print_ctx(session, row):
    from ..config import get_settings
    return dict(row=row, customer=session.get(Customer, row.customer_code) if row.customer_code else None, company=get_settings(),
                places=qq.PLACES, level_keys=qq.LEVEL_KEYS, level_short=qq.LEVEL_SHORT, level_hint=qq.LEVEL_HINT,
                maker=session.get(User, row.created_by), until=qq.valid_until(row), money=qq.money,
                groups_of=qq.machine_groups, trip_of=qq.trip_lines, tpl_of=qq.row_template, term_text=qq.term_text,
                ex_vat=qq.ex_vat, vat_box=qq.vat_total(row), vat_rate=_vat_rate())


@router.get('/hoi-gia/{qid}/in')
def print_page(request: Request, qid: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    row = qq.load(session, user, qid)
    return render(request, 'hoi_gia_in.jinja', **_print_ctx(session, row), back=f'/hoi-gia/{row.id}')


@public_router.get('/hg/{token}')
def quote_public(request: Request, token: str, session: Session = Depends(get_session)):
    """Khách mở link báo giá nhanh: không đăng nhập, chỉ bản báo giá cho khách (không linh kiện, giá vốn)."""
    row, state = qq.public(session, token)
    if state == 'ok':
        resp = render(request, 'hoi_gia_in.jinja', **_print_ctx(session, row), back='')
    else:
        from ..config import get_settings
        resp = render(request, 'hoi_gia_khach.jinja', state=state, co=get_settings(), status=404 if state == 'khong_co' else 410)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


def _detail(request, session, user, qid, error='', error_code='', status=200, text=None):
    row = qq.load(session, user, qid)
    customer = session.get(Customer, row.customer_code) if row.customer_code else None
    ticket = session.get(ServiceTicket, row.ticket_id) if row.ticket_id else None
    ticket_href = None
    if ticket:
        ticket_href = f'/quay-sua/{ticket.id}' if ticket.counter_intake and nav.allowed(user, '/quay-sua') else nav.ticket_url(user, ticket.id)
    err = request.query_params.get('loi_gui', '')
    if err and not error:
        error, error_code = ('Khách chưa chọn hoặc chưa gắn Zalo công ty, chưa gửi được. Hãy Sao chép rồi gửi bằng Zalo cá nhân.'
                             if err == 'NOT_LINKED' else 'Zalo chưa gửi được. Báo giá đã lưu, hãy thử lại hoặc Sao chép.'), err
    return render(request, 'hoi_gia_chi_tiet.jinja', row=row, customer=customer, link=qq.link(row), level_keys=qq.LEVEL_KEYS,
                  groups=qq.machine_groups(row), trip=qq.trip_lines(row), director=qq.is_director(user),
                  level_short=qq.LEVEL_SHORT, level_hint=qq.LEVEL_HINT, modes=qq.MODES, until=qq.valid_until(row), ticket=ticket, ticket_href=ticket_href, linked=bool(qq.linked_chat(session, row.customer_code)),
                  statuses=qq.STATUSES, places=qq.PLACES, range_text=qq.range_text, levels_text=qq.levels_text, money=qq.money,
                  open=row.status in qq.OPEN, conv=_can_convert(user), text=row.text if text is None else text,
                  saved=request.query_params.get('da_luu') == '1', copy=request.query_params.get('chep') == '1',
                  error=error, error_code=error_code, status=status)


@router.get('/hoi-gia/{qid}')
def detail(request: Request, qid: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _detail(request, session, user, qid)


ACTIONS = ('luu-tin', 'da-gui', 'gui-zalo', 'khong-sua', 'mo-lai', 'nhan', 'hen')


@router.post('/hoi-gia/{qid}/{action}')
def act(request: Request, qid: int, action: str, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    if action not in ACTIONS:
        raise BusinessError('NOT_FOUND', 'Không có thao tác này.', status=404)
    text = form.get('text')
    try:
        if action == 'luu-tin':
            qq.save_text(session, user, qid, text)
            return RedirectResponse(f'/hoi-gia/{qid}?da_luu=1', status_code=303)
        if action == 'da-gui':
            qq.mark_sent(session, user, qid, text)
        elif action == 'gui-zalo':
            qq.send_bot(session, user, qid, text)
        elif action == 'khong-sua':
            qq.decline(session, user, qid, str(form.get('note', '')))
        elif action == 'mo-lai':
            qq.reopen(session, user, qid)
        elif action in ('nhan', 'hen'):
            if text is not None:
                qq.save_text(session, user, qid, text)
            return RedirectResponse(f'/quay-sua/nhan?hg={qid}' if action == 'nhan' else f'/dich-vu/moi?hg={qid}', status_code=303)
    except BusinessError as exc:
        session.rollback()
        if exc.status in (403, 404):
            raise
        return _detail(request, session, user, qid, exc.message, exc.code, exc.status, text=str(text) if text is not None else None)
    return RedirectResponse(f'/hoi-gia/{qid}', status_code=303)
