(function() {
  document.querySelectorAll('[data-order-filter]').forEach(function(filter) {
    filter.querySelectorAll('input[type=date]').forEach(function(input) {
      input.addEventListener('change',function() { filter.querySelector('[data-live]').dispatchEvent(new Event('input')); });
    });
  });
  document.querySelectorAll('[data-order-cancel]').forEach(function(cancel) {
    cancel.addEventListener('submit',function(event) {
      if (!window.confirm('Hủy sẽ trả hàng về kho. Bạn có chắc chắn muốn hủy đơn?')) event.preventDefault();
    });
  });
  var form=document.querySelector('[data-order-form]');
  if (!form) return;
  var editable=form.dataset.orderEditable==='1', dirty=editable && form.dataset.orderUnsaved==='1';
  function changed() { if (editable) dirty=true; }
  function liquidationFulfillment() {
    var tech=form.querySelector('[name=fulfillment][value=THO_GIAO]');
    if (!tech) return;
    tech.required=true;
    var incompatible=tech.checked && !!form.querySelector('[data-liquidation="1"]:checked');
    tech.setCustomValidity(incompatible ? 'Hàng thanh lý giao tại kho hoặc kho giao, không giao qua thợ.' : '');
    var warning=form.querySelector('[data-liquidation-warning]');
    if (!warning) { warning=document.createElement('p');warning.dataset.liquidationWarning='1';warning.className='alert bad';var picked=tech.closest('[data-picked]');(picked || tech.closest('fieldset')).after(warning); }
    var block=tech.closest('[data-picked]');
    if(incompatible && block){block.querySelector('[data-picked-detail]').hidden=false;block.querySelector('[data-picked-summary]').hidden=true;}
    warning.hidden=!incompatible;warning.dataset.errorCode='THANH_LY_KHONG_GIAO_THO';
    warning.textContent='Hàng thanh lý giao tại kho hoặc kho giao, không giao qua thợ.';
  }
  form.addEventListener('change',liquidationFulfillment);
  liquidationFulfillment();

  function kind(row,clear) {
    var selected=row.querySelector('[data-order-kind]:checked'), goods=!selected || selected.value==='HANG';
    row.querySelectorAll('[data-order-goods]').forEach(function(el){ el.hidden=!goods; });
    if (!goods) { var gift=row.querySelector('[data-order-gift]'); if (gift) gift.checked=false; }
    if (goods || !clear) return;
    var input=row.querySelector('[name=product_code]'); input.value=''; input.dispatchEvent(new Event('stock-picked'));
    row.querySelector('[data-order-product-name]').textContent='';
    row.querySelector('.product-options').replaceChildren();
    row.querySelector('[data-order-warehouse][value=""]').checked=true;
  }
  function reindex() {
    form.querySelectorAll('[data-order-line]').forEach(function(row,index) {
      [['kind','kind'],['warehouse','warehouse'],['vat','vat'],['gift','gift']].forEach(function(pair) {
        row.querySelectorAll('[data-order-'+pair[0]+']').forEach(function(input) { input.name=pair[1]+'_'+index; });
      });
    });
  }
  form.querySelectorAll('[data-order-line]').forEach(function(row) { kind(row,false); });
  form.addEventListener('input',changed);
  // Dòng tặng kèm (TUẤN duyệt 29/12/2026): tích là đơn giá về 0 và khóa ô giá; máy chủ cũng tự ép giá 0.
  function giftRow(row,touch) {
    var gift=row.querySelector('[data-order-gift]'), price=row.querySelector('[name=unit_price]');
    if (!gift || !price) return;
    row.classList.toggle('line-gift',gift.checked); price.readOnly=gift.checked;
    if (gift.checked && price.value!=='0') { price.value='0'; if (touch) price.dispatchEvent(new Event('input',{bubbles:true})); }
    else if (!gift.checked && touch && price.value==='0') { price.value=''; price.dispatchEvent(new Event('input',{bubbles:true})); }
  }
  form.querySelectorAll('[data-order-line]').forEach(function(row){ giftRow(row,false); });
  form.addEventListener('change',function(e){ if (e.target.matches('[data-order-gift]')) giftRow(e.target.closest('[data-order-line]'),true); });
  form.addEventListener('change',function(event) {
    changed();
    if (editable && event.target.matches('[data-order-kind]')) kind(event.target.closest('[data-order-line]'),true);
  });
  form.addEventListener('click',function(event) {
    if (!editable) return;
    var button=event.target.closest('[data-order-add]');
    if (button) {
      var row=newRow(); row.classList.add('line-open');
      if (button.dataset.orderAdd==='KHAC') {
        row.querySelector('[data-order-kind][value=KHAC]').checked=true; kind(row,true); row.dataset.pickedProduct='1';
        changed(); row.querySelector('[name=description]').focus(); return;
      }
      changed(); row.querySelector('[name=product_code]').focus(); return;
    }
    button=event.target.closest('[data-order-remove]');
    if (button) { button.closest('[data-order-line]').remove(); reindex(); changed(); return; }
    button=event.target.closest('[data-order-pick]');
    if (!button) return;
    var picker=button.closest('[data-picker]'), input=picker.querySelector('input'), row=button.closest('[data-order-line]');
    window.pickAvailability(button); input.value=button.dataset.orderPick; input.dispatchEvent(new Event('stock-picked'));
    picker.querySelector('.product-options').replaceChildren();
    if (button.dataset.kind==='customer') {
      form.querySelector('[data-order-customer-name]').textContent=button.dataset.name;
      form.dataset.returning=button.dataset.returning==='1' ? '1' : '0'; if (window.tdLeadState) window.tdLeadState();

    } else applyProduct(row,button);
    changed();
  });
  function applyProduct(row,button) {
      // Số để bảng soát trước khi chốt so sánh: giá bán, giá và số lượng lần mua trước của khách.
      row.dataset.salePrice=button.dataset.price||''; row.dataset.lastPrice=button.dataset.lastPrice||''; row.dataset.lastQty=button.dataset.lastQty||'';
      row.dataset.pickedProduct='1'; row.querySelector('[name=description]').title=button.dataset.orderPick||button.dataset.code||'';
      var previous=row.querySelector('[data-order-warehouse]:checked'), selected=previous ? previous.value : '';
      var group=row.querySelector('[data-order-warehouse]').closest('.seg');
      group.querySelectorAll('[data-liquidation-warehouse]').forEach(function(label){label.remove();});
      JSON.parse(button.dataset.liquidationChoices || '[]').forEach(function(wh){
        var label=document.createElement('label');label.dataset.liquidationWarehouse='1';
        var radio=document.createElement('input');radio.type='radio';radio.name=group.querySelector('input').name;radio.value=wh.code;radio.dataset.orderWarehouse='';radio.dataset.liquidation='1';radio.checked=wh.code===selected;
        var text=document.createElement('span'),name=document.createElement('i');name.className='wh-name';name.textContent=' · Kho Chờ Xử lý · thanh lý còn '+wh.available;text.append(wh.code,name);label.append(radio,text);group.append(label);
      });
      if(!group.querySelector('input:checked')) group.querySelector('input[value=""]').checked=true;
      liquidationFulfillment();
      var availability=row.querySelector('[data-availability-summary]');
      if(button.hasAttribute('data-available')) availability.dataset.available=button.dataset.available; else delete availability.dataset.available;
      row.querySelector('[data-order-product-name]').textContent=button.dataset.name;
      var serialField=row.querySelector('[data-counter-serials]'); if(serialField) serialField.hidden=button.dataset.trackSerial!=null?button.dataset.trackSerial!=='1':!(Number(button.dataset.warrantyMonths)>0);
      row.querySelector('[name=description]').value=button.dataset.name;
      row.querySelector('[name=unit]').value=button.dataset.unit;
      var price=row.querySelector('[name=unit_price]');
      // Giá niêm yết / lần trước là giá chưa VAT; gia-vat.js cộng VAT khi đơn chọn "Đã gồm VAT".
      var shown=function(raw){ return window.tdShownPrice ? window.tdShownPrice(row,raw) : String(raw||'').replace(/\B(?=(\d{3})+(?!\d))/g,'.'); };
      // Khách sỉ (TUẤN duyệt 29/12/2026): mã có giá sỉ thì điền giá sỉ, ưu tiên hơn giá lần trước; mã chưa có thì dùng như cũ và nhắc.
      var wholesale=button.dataset.wholesale==='1';
      if (!price.dataset.userTyped) price.value=shown(wholesale ? button.dataset.price : (button.dataset.lastPrice || button.dataset.price));
      var last=button.dataset.lastPrice ? 'Giá lần trước '+button.dataset.lastDate+': '+shown(button.dataset.lastPrice) : '';
      row.querySelector('[data-last-price-hint]').textContent=wholesale ? 'Giá sỉ · giá lẻ '+shown(button.dataset.retail)+(last ? ' · '+last : '') : (button.dataset.noWholesale==='1' ? 'Chưa có giá sỉ, dùng giá lẻ'+(last ? ' · '+last : '') : last);
  }

  // Dòng Khác: gõ/nhấn ô tên hiện dịch vụ một giá của Bảng giá (TUẤN 30/12/2026); chọn là điền tên, ĐVT, giá chưa VAT, vẫn sửa được.
  var svcTimer, svcSeq=0;
  function svcRow(el) { var row=el.closest && el.closest('[data-order-line]'); var k=row && row.querySelector('[data-order-kind][value=KHAC]'); return k && k.checked ? row : null; }
  function svcLoad(input) {
    var row=svcRow(input); if (!row || !editable) return;
    var box=row.querySelector('[data-svc-options]'), current=++svcSeq;
    fetch('/don-ban/tim-dich-vu?'+new URLSearchParams({q:input.value}),{credentials:'same-origin'}).then(function(r){ if (!r.ok) throw new Error(); return r.text(); })
      .then(function(html){ if (current===svcSeq && document.activeElement===input) box.innerHTML=html; }).catch(function(){ box.replaceChildren(); });
  }
  form.addEventListener('input',function(e){ if (!e.target.matches('[name=description]') || !svcRow(e.target)) return; clearTimeout(svcTimer); var t=e.target; svcTimer=setTimeout(function(){ svcLoad(t); },200); });
  form.addEventListener('focusin',function(e){ if (e.target.matches('[name=description]') && svcRow(e.target)) svcLoad(e.target); });
  form.addEventListener('focusout',function(e){ if (!e.target.matches('[name=description]')) return; var box=e.target.closest('[data-order-line]').querySelector('[data-svc-options]'); setTimeout(function(){ if (!box.contains(document.activeElement)) box.replaceChildren(); },200); });
  form.addEventListener('click',function(e){
    var b=e.target.closest('[data-svc-pick]'); if (!b || !editable) return;
    var row=b.closest('[data-order-line]'), price=row.querySelector('[name=unit_price]');
    row.querySelector('[name=description]').value=b.dataset.name;
    row.querySelector('[name=unit]').value=b.dataset.unit;
    price.value=window.tdShownPrice ? window.tdShownPrice(row,b.dataset.price) : String(b.dataset.price).replace(/\B(?=(\d{3})+(?!\d))/g,'.');
    row.querySelector('[data-last-price-hint]').textContent='Giá Bảng giá dịch vụ';
    b.closest('[data-svc-options]').replaceChildren();
    price.dispatchEvent(new Event('input',{bubbles:true})); changed();
  });

  // Bản 2: VAT từng dòng chỉ hiện mức đang chọn, bấm để đổi vòng; SĐT khách tự điền khi chọn khách.
  form.addEventListener('click',function(e){
    var label=e.target.closest('.qline-vat label, .qline-wh label');
    if (!label || !editable) return;
    var seg=label.closest('.seg'), radios=[].slice.call(seg.querySelectorAll('input[type=radio]')), cur=label.querySelector('input');
    var other=[].slice.call(seg.querySelectorAll('label')).filter(function(l){ return l!==label; })[0];
    // Chỉ khi đang ở dạng gọn (các mức khác bị ẩn) mới đổi vòng; điện thoại vẫn bấm chọn trực tiếp.
    if (!cur.checked || !other || getComputedStyle(other).display!=='none') return;
    e.preventDefault();
    if (seg.closest('.qline-wh')) radios=radios.filter(function(r){ return r.value || r===cur; });
    if (radios.length<2) return;
    var next=radios[(radios.indexOf(cur)+1)%radios.length]; next.checked=true;
    next.dispatchEvent(new Event('change',{bubbles:true}));
  });
  form.addEventListener('click',function(e){
    var b=e.target.closest('[data-kind=customer]'), phone=form.querySelector('[data-customer-phone]');
    if (b && phone) phone.value=(b.dataset.phone||'').split(' · ')[0];  // SĐT người nhận: số đầu của khách, sửa được
  });
  // ---- Màn 3 cột: tra giá + tồn, thêm nhanh, VAT cả đơn, chọn nhanh ngày hẹn (chỉ giao diện) ----
  // Nút chọn một lần cho cả đơn (kho, VAT): value '*' = các dòng đang khác nhau.
  function pickGroup(el) {
    if (!el) return null;
    var g={el:el,
      get value() { return el.dataset.value; },
      set value(v) {
        el.dataset.value=v;
        el.querySelectorAll('[data-pick]').forEach(function(b){ b.classList.toggle('on',b.dataset.pick===v); b.setAttribute('aria-pressed',b.dataset.pick===v ? 'true' : 'false'); });
        el.querySelector('[data-pick-mixed]').hidden=v!=='*';
      },
      addEventListener: function(type,fn) { el.addEventListener('click',function(e){ var b=e.target.closest('[data-pick]'); if (!b) return; g.value=b.dataset.pick; fn(); }); }};
    g.value=el.dataset.value;
    return g;
  }
  var lines=form.querySelector('[data-order-lines]'), vatAll=pickGroup(form.querySelector('[data-order-vat-all]')), whAll=pickGroup(form.querySelector('[data-order-wh-all]'));
  function warehouse() { return whAll && whAll.value!=='*' ? whAll.value : (form.dataset.defaultWarehouse||''); }
  function setWarehouse(row,code) {
    var radio=row.querySelector('[data-order-warehouse][value="'+code+'"]');
    if (!radio || radio.checked) return;
    radio.checked=true;
    var summary=row.querySelector('[data-availability-summary]'); summary.textContent=''; delete summary.dataset.available;
  }
  function syncLines() {
    var rows=form.querySelectorAll('[data-order-line]'), count=form.querySelector('[data-line-count]'), empty=form.querySelector('[data-lines-empty]');
    if (count) count.textContent=rows.length+' dòng';
    if (empty) empty.hidden=rows.length>0;
    if (!vatAll) return;
    var rates={}; rows.forEach(function(row){ var c=row.querySelector('[data-order-vat]:checked'); if (c) rates[c.value]=1; });
    var keys=Object.keys(rates);
    if (keys.length===1) vatAll.value=keys[0]; else if (keys.length>1) vatAll.value='*';
    if (!whAll) return;
    var whs={}; rows.forEach(function(row){ var k=row.querySelector('[data-order-kind]:checked'), c=row.querySelector('[data-order-warehouse]:checked'); if (k && k.value==='HANG' && c) whs[c.value]=1; });
    var w=Object.keys(whs);
    if (w.length===1) whAll.value=w[0]; else if (w.length>1) whAll.value='*';
  }
  function newRow() {
    var row=document.querySelector('#order-line-template').content.firstElementChild.cloneNode(true);
    lines.appendChild(row); reindex();
    row.querySelectorAll('[data-live]').forEach(window.bindLive);
    row.querySelectorAll('[data-money]').forEach(window.bindMoney);
    if (vatAll && vatAll.value!=='*') row.querySelectorAll('[data-order-vat]').forEach(function(r){ r.checked=r.value===vatAll.value; });
    if (whAll && whAll.value!=='*') setWarehouse(row,whAll.value);
    return row;
  }
  // Nhập nhanh: thêm xong nhảy tới Số lượng của dòng đó (điện thoại thì mở dòng ra trước).
  function focusQty(row) {
    var qty=row.querySelector('[name=qty]');
    if (!qty.offsetParent) { row.classList.add('line-open'); var s=row.querySelector('[data-line-summary]'); if (s) s.setAttribute('aria-expanded','true'); }
    qty.focus(); qty.select(); qty.scrollIntoView({block:'nearest'});
  }
  function addProduct(b,count) {
    var code=b.dataset.code, wh=warehouse(), hit=null, add=count||1;
    form.querySelectorAll('[data-order-line]').forEach(function(row){
      var w=row.querySelector('[data-order-warehouse]:checked');
      if (row.querySelector('[name=product_code]').value.trim().toUpperCase()===code && (!wh || (w && w.value===wh))) hit=hit||row;
    });
    if (hit) {
      var q=hit.querySelector('[name=qty]'), n=Number(q.value.replace(',','.'))||0;
      q.value=String(Math.round((n+add)*1000)/1000).replace('.',',');
      // Chọn lại hàng đã có: cộng vào dòng cũ, báo rõ để không tưởng là nhập trùng.
      if (window.tdToast) window.tdToast('Đã có '+(hit.querySelector('[name=description]').value||code)+': tăng số lượng lên '+q.value);
    } else {
      hit=newRow();
      var input=hit.querySelector('[name=product_code]'); input.value=code; input.dispatchEvent(new Event('stock-picked'));
      hit.querySelector('[data-availability-summary]').textContent=b.dataset.availabilityText||'';
      applyProduct(hit,b);
      hit.dataset.lineEdited='1'; hit.dataset.pickedProduct='1'; hit.querySelector('[name=description]').title=code; hit.classList.remove('line-open','line-error');      if (add!==1) hit.querySelector('[name=qty]').value=String(add);
    }
    hit.classList.remove('qline-flash'); void hit.offsetWidth; hit.classList.add('qline-flash');
    hit.querySelector('[name=qty]').dispatchEvent(new Event('input',{bubbles:true}));
    changed(); syncLines();
    return hit;
  }
  var browse=form.querySelector('[data-browse]');
  if (browse && editable) {
    var bq=browse.querySelector('[data-browse-q]'), list=browse.querySelector('[data-browse-list]'), group='', timer, seq=0, hl=0, moved=false, latest=Promise.resolve();
    // "3*107a": thêm 3 cái mã khớp đầu; phần sau dấu * mới là chữ tìm.
    function typed() { var m=/^\s*(\d{1,4})\s*\*\s*(\S.*)$/.exec(bq.value); return m ? {count:Number(m[1])||1,q:m[2]} : {count:1,q:bq.value}; }
    function choices() { return [].slice.call(list.querySelectorAll('[data-browse-add]')); }
    function mark() {
      var all=choices(); hl=Math.max(0,Math.min(hl,all.length-1));
      all.forEach(function(b,i){ var item=b.closest('.qb-item')||b; item.classList.toggle('qb-hl',i===hl); if (i===hl && moved) item.scrollIntoView({block:'nearest'}); });
    }
    function load() {
      var current=++seq, params=new URLSearchParams({q:typed().q, nhom:group, customer_code:form.querySelector('[name=customer_code]').value, warehouse:warehouse()});
      var done=fetch('/don-ban/san-pham?'+params,{credentials:'same-origin'}).then(function(r){ if (!r.ok) throw new Error(); return r.text(); })
        .then(function(html){ if (current===seq) { list.innerHTML=html; hl=0; moved=false; if (window.tdMarkHits) window.tdMarkHits(list,typed().q); mark(); } })
        .catch(function(){ if (current===seq) list.textContent='Không tải được danh sách, hãy thử lại.'; });
      latest=done;
      return done;
    }
    // Thêm dòng đang sáng: xóa ô tìm, đóng danh sách, nhảy xuống Số lượng.
    function take(b,count) {
      var row=addProduct(b,count);
      bq.value=''; clearTimeout(timer); timer=null; load(); list.hidden=true;
      focusQty(row);
    }
    bq.addEventListener('input',function(){ clearTimeout(timer); timer=setTimeout(function(){ timer=null; load(); },200); });
    bq.addEventListener('keydown',function(e){
      if (e.key==='ArrowDown' || e.key==='ArrowUp') {
        e.preventDefault(); list.hidden=false; moved=true; hl+=e.key==='ArrowDown' ? 1 : -1; mark(); return;
      }
      if (e.key!=='Enter') return;
      e.preventDefault();
      if (!bq.value.trim() && !moved) return;
      var want=typed().count;
      // Gõ nhanh rồi Enter ngay (máy quét mã): chờ kết quả của chữ vừa gõ rồi mới thêm.
      var go=function(){ var b=choices()[hl]; if (b) take(b,want); else if (window.tdToast) window.tdToast('Không có mã nào khớp "'+typed().q+'".','bad'); };
      if (timer) { clearTimeout(timer); timer=null; load(); }
      latest.then(go);
    });
    browse.addEventListener('click',function(e){
      var g=e.target.closest('[data-browse-group]');
      if (g) { group=g.dataset.browseGroup; browse.querySelectorAll('[data-browse-group]').forEach(function(x){ x.classList.toggle('on',x===g); }); load(); return; }
      var b=e.target.closest('[data-browse-add]');
      if (b) take(b,typed().count);
    });
    // Enter trong dòng: Số lượng → Đơn giá → về ô tìm. Enter không bao giờ gửi form ở đây.
    lines.addEventListener('keydown',function(e){
      if (e.key!=='Enter' || !e.target.matches('input')) return;
      var row=e.target.closest('[data-order-line]'); if (!row) return;
      e.preventDefault();
      if (e.target.name==='product_code') return; // ô chọn hàng tự xử lý Enter (base.jinja)
      if (e.target.name==='qty') { var price=row.querySelector('[name=unit_price]'); price.focus(); price.select(); return; }
      if (e.target.name==='unit_price') { bq.focus(); bq.select(); list.hidden=false; return; }
      var qty=row.querySelector('[name=qty]'); qty.focus(); qty.select();
    });
    document.addEventListener('keydown',function(e){ if (e.key==='F2') { e.preventDefault(); bq.focus(); bq.select(); list.hidden=false; } });
    form.querySelector('[name=customer_code]').addEventListener('stock-picked',function(){ setTimeout(load,0); });
  }
  if (vatAll && editable) vatAll.addEventListener('change',function(){
    var rate=vatAll.value;
    if (rate==='*') return;
    form.querySelectorAll('[data-order-vat]').forEach(function(r){ if (r.value===rate) r.checked=true; });
    changed(); lines.dispatchEvent(new Event('change',{bubbles:true}));
  });
  if (whAll && editable) whAll.addEventListener('change',function(){
    var code=whAll.value;
    if (code==='*') return;
    form.querySelectorAll('[data-order-line]').forEach(function(row){ var k=row.querySelector('[data-order-kind]:checked'); if (k && k.value==='HANG') { setWarehouse(row,code); refreshStock(row); } });
    changed(); lines.dispatchEvent(new Event('change',{bubbles:true}));
    if (browse) load();
  });
  form.addEventListener('change',function(e){ if (e.target.matches('[data-order-vat],[data-order-warehouse],[data-order-kind]')) syncLines(); });
  form.addEventListener('click',function(e){
    if (!editable) return;
    var d=e.target.closest('[data-promise-days]');
    if (d) {
      var t=new Date(); t.setDate(t.getDate()+Number(d.dataset.promiseDays));
      var v=form.querySelector('[name=promised_date]');
      v.value=t.getFullYear()+'-'+String(t.getMonth()+1).padStart(2,'0')+'-'+String(t.getDate()).padStart(2,'0');
      v.dispatchEvent(new Event('input',{bubbles:true})); return;
    }
    if (e.target.closest('[data-order-clear]')) {
      if (!form.querySelector('[data-order-line]') || !confirm('Xóa tất cả dòng hàng?')) return;
      form.querySelectorAll('[data-order-line]').forEach(function(row){ row.remove(); });
      reindex(); changed(); syncLines();
    }
  });
  // Ô Tồn: so tồn khả dụng của kho đang chọn với số lượng; đổi kho thì tải lại tồn.
  function qtyOf(row) { return Number((row.querySelector('[name=qty]').value||'').replace(',','.'))||0; }
  function badge(row) {
    var el=row.querySelector('[data-stock-badge]'); if (!el) return;
    var k=row.querySelector('[data-order-kind]:checked'), s=row.querySelector('[data-availability-summary]');
    var has=s && s.dataset.available!==undefined && (!k || k.value==='HANG');
    el.classList.remove('ok','no'); row.classList.remove('line-short');
    if (!has) { el.textContent=''; return; }
    var left=Number(s.dataset.available)-qtyOf(row), fmt=function(n){ return String(Math.round(n*1000)/1000).replace('.',','); };
    if (left>=0) { el.textContent='Còn '+fmt(Number(s.dataset.available)); el.classList.add('ok'); }
    else { el.textContent='Thiếu '+fmt(-left); el.classList.add('no'); row.classList.add('line-short'); }
  }
  function refreshStock(row) {
    var code=row.querySelector('[name=product_code]').value.trim(), wh=row.querySelector('[data-order-warehouse]:checked'), s=row.querySelector('[data-availability-summary]');
    if (!s) return;
    if (!code || !wh || !wh.value) { delete s.dataset.available; badge(row); return; }
    var want=code+'|'+wh.value; row.dataset.stockKey=want;
    fetch('/don-ban/tim-hang?'+new URLSearchParams({q:code,warehouse:wh.value}),{credentials:'same-origin'}).then(function(r){ if (!r.ok) throw new Error(); return r.text(); }).then(function(html){
      if (row.dataset.stockKey!==want) return;
      var box=document.createElement('div'); box.innerHTML=html;
      var hit=[].slice.call(box.querySelectorAll('[data-order-pick]')).filter(function(b){ return b.dataset.orderPick.toUpperCase()===code.toUpperCase(); })[0];
      if (hit && hit.hasAttribute('data-available')) { s.dataset.available=hit.dataset.available; s.textContent=hit.dataset.availabilityText||''; } else delete s.dataset.available;
      badge(row);
    }).catch(function(){});
  }
  form.addEventListener('input',function(e){ var row=e.target.closest('[data-order-line]'); if (row && e.target.name==='qty') badge(row); });
  form.addEventListener('change',function(e){
    var row=e.target.closest('[data-order-line]'); if (!row) return;
    if (e.target.matches('[data-order-warehouse]')) refreshStock(row); else badge(row);
  });
  form.addEventListener('click',function(e){ if (e.target.closest('[data-step], [data-order-pick]')) { var row=e.target.closest('[data-order-line]'); if (row) setTimeout(function(){ badge(row); },0); } });
  form.querySelectorAll('[data-order-line]').forEach(badge);
  // Ô tìm hàng: danh sách thả xuống khi bấm vào hoặc gõ; bấm ra ngoài hoặc Esc thì đóng.
  if (browse && editable) {
    var drop=browse.querySelector('[data-browse-list]'), q=browse.querySelector('[data-browse-q]');
    var open=function(){ drop.hidden=false; }, close=function(){ drop.hidden=true; };
    q.addEventListener('focus',open); q.addEventListener('input',open);
    q.addEventListener('keydown',function(e){ if (e.key==='Escape') { close(); q.blur(); } });
    document.addEventListener('click',function(e){ if (!browse.contains(e.target)) close(); });

  }
  // Địa chỉ giao chỉ cần khi thợ giao hoặc gửi vận chuyển.
  var addr=form.querySelector('[data-ship-address]');
  if (addr) form.addEventListener('change',function(e){
    if (!e.target.matches('[name=fulfillment]')) return;
    addr.hidden=!(['THO_GIAO','VAN_CHUYEN'].indexOf(e.target.value)>=0 || addr.querySelector('textarea').value.trim());
  });
  if (lines) { new MutationObserver(syncLines).observe(lines,{childList:true}); syncLines(); }
  document.querySelectorAll('[data-order-confirm]').forEach(function(confirm) { confirm.addEventListener('submit',function(event) {
    if (!dirty) return;
    event.preventDefault();
    var warning=form.querySelector('[data-order-warning]'); warning.hidden=false;
    warning.textContent='Có thay đổi chưa lưu. Bấm Lưu đơn trước khi Chốt đơn.';
    warning.scrollIntoView({block:'center'});
  }); });
})();

(function () {
  document.querySelectorAll('[data-order-terms]').forEach(function (block) {
    function update() {
      var fulfillment=block.querySelector('[name=fulfillment]:checked');
      var term=block.querySelector('[name=payment_term]:checked');
      if (!fulfillment || !term) return;
      block.querySelector('[data-debt-days]').hidden=term.value!=='CONG_NO';
      block.querySelector('[data-deposit-amount]').hidden=term.value!=='DAT_COC';
      var receiving={TAI_QUAY:'Chốt xong giữ hàng, sẵn sàng giao tại quầy.',KHACH_LAY_SAU:'Chốt xong giữ hàng, chờ khách đến lấy; nhắc khi quá ngày hẹn.',THO_GIAO:'Chốt xong giữ hàng; đơn có nhãn thợ giao để xử lý tiếp.',VAN_CHUYEN:'Giao hàng theo số thực và ghi đơn vị vận chuyển, mã vận đơn.'};
      var payment={TRA_NGAY:'Trả ngay: báo thu khi nhận tiền; tại quầy có thể dùng một nút để chốt, giao, báo thu.',DAT_COC:'Nhắc thu cọc, không chặn giao. Số cọc dự kiến chưa ghi tiền.',CONG_NO:'Chốt kiểm hạn mức; hạn thanh toán tính từ ngày giao đầu còn hiệu lực.'};
      block.querySelector('[data-terms-hint]').textContent=receiving[fulfillment.value]+' '+payment[term.value];
      // Tại quầy + Trả ngay: nút chính thành Bán tại quầy (chốt + giao đủ + báo thu một lần).
      var primary=block.querySelector('[data-counter-label]');
      if (primary) {
        var counter=fulfillment.value==='TAI_QUAY' && term.value==='TRA_NGAY';
        // Tại quầy + Công nợ (TUẤN duyệt 29/12/2026): nút chính thành Chốt và giao luôn (chốt + giao đủ, ghi nợ, không thu).
        var debtNow=fulfillment.value==='TAI_QUAY' && term.value==='CONG_NO';
        primary.textContent=counter ? primary.dataset.counterLabel : debtNow ? primary.dataset.debtLabel : primary.dataset.normalLabel;
        primary.value=counter ? 'counter' : debtNow ? 'deliver_now' : primary.dataset.normalThen;
        block.querySelectorAll('[data-counter-sale],[data-counter-alt]').forEach(function (el) { el.hidden=!counter; });
        block.querySelectorAll('[data-debt-now],[data-debt-alt]').forEach(function (el) { el.hidden=!debtNow; });
      }
      var debtBox=block.querySelector('[data-debt-box]');
      if (debtBox) { debtBox.hidden=term.value!=='CONG_NO'; debtAfter(block); }
    }
    block.addEventListener('change',update); update();
    var sum=block.querySelector('[data-line-sum=total]');
    if (sum && block.querySelector('[data-debt-box]') && window.MutationObserver) new MutationObserver(function () { debtAfter(block); }).observe(sum,{childList:true,characterData:true,subtree:true});
  });
  // Khung Công nợ của khách: "Sau đơn này" = đang nợ + đơn chốt chưa giao + tổng đơn đang gõ.
  function debtAfter(block) {
    var box=block.querySelector('[data-debt-box]'), sum=block.querySelector('[data-line-sum=total]');
    if (!box || box.hidden) return;
    var total=sum ? Number((sum.textContent.match(/[0-9.]+/)||[''])[0].replace(/\./g,''))||0 : 0;
    var after=Number(box.dataset.debt)+Number(box.dataset.committed)+total, limit=Number(box.dataset.limit), allowed=box.dataset.allow==='1';
    var dots=function (n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g,'.'); };
    box.querySelector('[data-debt-after]').textContent=dots(after)+' đ';
    var bar=box.querySelector('[data-debt-bar]'); if (bar) bar.value=Math.min(after,limit);
    var note=box.querySelector('[data-debt-note]'), over=!allowed || after>limit;
    note.textContent=!allowed ? 'Khách chưa được nợ. Vẫn chốt được, đơn ghi dấu để theo dõi.' : over ? 'Vượt hạn mức '+dots(after-limit)+' đ. Vẫn chốt được, đơn ghi dấu vượt hạn mức.' : 'Còn trong hạn mức, còn '+dots(limit-after)+' đ.';
    box.classList.toggle('qf-debt-over',over);
    var days=block.querySelector('[name=due_days]'), due=box.querySelector('[data-debt-due]');
    if (days && due) due.textContent=(days.value||'30')+' ngày';
  }
})();

// Mua lại (TUẤN duyệt 29/12/2026): cảnh báo giá đổi / hết tồn trên đơn nháp vừa chép; bấm chip là sửa thẳng dòng tương ứng.
(function () {
  var box=document.querySelector('[data-reorder-box]'), lines=document.querySelector('[data-order-lines]');
  if (!box || !lines) return;
  var rows=Array.prototype.slice.call(lines.querySelectorAll('[data-order-line]'));
  box.addEventListener('click', function (event) {
    var chip=event.target.closest('button'), warn=chip && chip.closest('[data-reorder-line]');
    if (!warn) return;
    var row=rows[Number(warn.dataset.reorderLine)];
    if (!row || !row.isConnected) { warn.remove(); return; }
    if (chip.dataset.reorderSet) {
      var price=row.querySelector('[name=unit_price]'); price.value=chip.dataset.reorderSet;
      price.dispatchEvent(new Event('input',{bubbles:true})); price.dispatchEvent(new Event('change',{bubbles:true}));
      warn.querySelectorAll('button').forEach(function (b) { b.classList.toggle('on',b===chip); });
    } else if (chip.dataset.reorderWh) {
      var wh=row.querySelector('[data-order-warehouse][value="'+chip.dataset.reorderWh+'"]');
      if (wh) { wh.checked=true; wh.dispatchEvent(new Event('change',{bubbles:true})); }
      warn.remove();
    } else if (chip.hasAttribute('data-reorder-drop')) {
      var del=row.querySelector('[data-order-remove]'); if (del) del.click();
      box.querySelectorAll('[data-reorder-line="'+warn.dataset.reorderLine+'"]').forEach(function (el) { el.remove(); });
    }
  });
})();

// Đổi khách của đơn nháp (TUẤN 03/11/2026): form riêng ngoài form đơn, chọn khách từ ô tìm.
(function () {
  document.querySelectorAll('[data-change-customer]').forEach(function (box) {
    box.addEventListener('click', function (event) {
      var b = event.target.closest('[data-order-pick]');
      if (!b) return;
      box.querySelector('input[name=customer_code]').value = b.dataset.orderPick;
      box.querySelector('[data-change-customer-name]').textContent = b.dataset.orderPick + ' · ' + b.dataset.name;
      box.querySelector('.change-customer-options').replaceChildren();
      box.querySelector('[data-change-customer-save]').disabled = false;
    });
  });
  document.querySelectorAll('[data-open-change-customer]').forEach(function (a) {
    a.addEventListener('click', function () { var d = document.getElementById('doi-khach'); if (d) d.open = true; });
  });
})();

// Soát lại trước khi chốt (TUẤN duyệt 29/12/2026). 42 lần mở lại đơn trong 90 ngày đều xảy ra trong 1 giờ sau chốt vì nhầm giá, số lượng, kho.
// Chốt và giao luôn / Bán tại quầy (xuất kho ngay): luôn hiện. Lưu và chốt: chỉ hiện khi có điểm khác thường.
(function () {
  var form=document.querySelector('form[data-order-form]'), dialog=document.querySelector('[data-review]');
  if (!form || !dialog || !dialog.showModal || !form.requestSubmit) return;
  var list=dialog.querySelector('[data-review-list]'), flagsBox=dialog.querySelector('[data-review-flags]'), ok=dialog.querySelector('[data-review-ok]');
  var passed=false, submitter=null, leadBox=dialog.querySelector('[data-review-lead]');
  // Khách có đơn đầu tiên và chưa chọn nguồn: hỏi một chạm ngay trong bảng soát (không bắt buộc).
  function askLead() { var input=form.querySelector('[data-lead-pick] [name=lead_source]'); return !!(leadBox && input && !input.value && form.dataset.returning!=='1'); }
  function digits(text) { return String(text||'').replace(/[^0-9]/g,''); }
  function dots(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g,'.'); }
  function shown(row,raw) { return digits(window.tdShownPrice ? window.tdShownPrice(row,raw) : raw); }
  function checkedText(name) { var r=form.querySelector('[name='+name+']:checked'); return r ? r.closest('label').textContent.trim() : ''; }
  function add(label,value,flags) {
    var dt=document.createElement('dt'), dd=document.createElement('dd'); dt.textContent=label; dd.textContent=value;
    (flags||[]).forEach(function (f) { var s=document.createElement('span'); s.className='rv-flag'; s.textContent=f; dd.append(' ',s); });
    list.append(dt,dd);
  }
  function build() {
    list.replaceChildren(); var count=0, warehouses={}, rates={};
    var code=form.querySelector('[name=customer_code]'), name=form.querySelector('[data-order-customer-name]');
    var card=form.querySelector('[data-card-title]');
    add('Khách',(card && card.textContent.trim()) || [code ? code.value : '', name ? name.textContent.trim() : ''].filter(Boolean).join(' · ') || '—');
    var term=checkedText('payment_term'), days=form.querySelector('[name=due_days]');
    if (form.querySelector('[name=payment_term]:checked') && form.querySelector('[name=payment_term]:checked').value==='CONG_NO' && days) term+=' '+(days.value||'30')+' ngày';
    add('Nhận hàng · thanh toán',checkedText('fulfillment')+' · '+term);
    form.querySelectorAll('[data-order-lines] [data-order-line]').forEach(function (row) {
      var kind=row.querySelector('[data-order-kind]:checked'), goods=!kind || kind.value==='HANG';
      var desc=row.querySelector('[name=description]').value || (row.querySelector('[name=product_code]')||{}).value || 'Dòng chưa có tên';
      var qty=row.querySelector('[name=qty]').value, unit=row.querySelector('[name=unit]').value, priceBox=row.querySelector('[name=unit_price]');
      var gift=row.querySelector('[data-order-gift]'), isGift=goods && gift && gift.checked, flags=[];
      var price=digits(priceBox.value), wh=row.querySelector('[data-order-warehouse]:checked');
      var vat=row.querySelector('[data-order-vat]:checked'); if (vat) rates[vat.value]=1;
      if (goods && wh && wh.value) warehouses[wh.value]=1;
      if (goods && !isGift) {
        var sale=row.dataset.salePrice ? shown(row,row.dataset.salePrice) : '', last=row.dataset.lastPrice ? shown(row,row.dataset.lastPrice) : '';
        if (price && sale && sale!=='0' && price!==sale && price!==last) flags.push('giá bán '+dots(sale));
        var before=Number(row.dataset.lastQty||0), now=Number(String(qty).replace(',','.'));
        if (before>0 && now>0 && Math.abs(now-before)>=3 && (now>=before*3 || now*3<=before)) flags.push('lần trước mua '+before);
      }
      count+=flags.length;
      add(desc,qty+' '+unit+' × '+(isGift ? '0 (tặng kèm)' : (priceBox.value || 'giá mã hàng'))+(goods && wh && wh.value ? ' · '+wh.value : ''),flags);
    });
    var whs=Object.keys(warehouses), whFlags=whs.length>1 ? [whs.length+' kho'] : []; count+=whFlags.length;
    if (whs.length) add('Kho xuất',whs.join(', '),whFlags);
    var vats=Object.keys(rates), vatFlags=vats.length>1 ? ['nhiều mức VAT'] : []; count+=vatFlags.length;
    add('VAT',vats.map(function (v) { return v+'%'; }).join(', ') || '—',vatFlags);
    var total=form.querySelector('[data-line-sum=total]');
    var dt=document.createElement('dt'), dd=document.createElement('dd'); dt.className=dd.className='tot-main'; dt.textContent='Tổng gồm VAT'; dd.textContent=(total ? total.textContent.trim() : '—')+' đ'; list.append(dt,dd);
    flagsBox.hidden=!count; flagsBox.textContent=count ? 'Có '+count+' điểm khác thường, nhìn lại giá, số lượng và kho trước khi chốt.' : '';
    return count;
  }
  form.addEventListener('submit',function (event) {
    var by=event.submitter;
    if (passed || event.defaultPrevented || !by || !by.hasAttribute('data-next-primary')) return;
    var then=by.value, always=then==='deliver_now' || then==='counter';
    if (!always && then!=='confirm') return;
    var count=build(), ask=askLead();
    if (leadBox) leadBox.hidden=!ask;
    if (!always && !count && !ask) return;
    event.preventDefault(); submitter=by;
    ok.textContent='Đúng rồi, '+by.textContent.trim().toLowerCase();
    dialog.showModal();
  });
  ok.addEventListener('click',function () { passed=true; dialog.close(); form.requestSubmit(submitter); passed=false; });
  dialog.querySelector('[data-review-back]').addEventListener('click',function () { dialog.close(); });
})();

// Nguồn khách (TUẤN duyệt 29/12/2026): khách cũ thì hiện nhãn "app tự ghi", khách mới thì hiện gợi ý bấm nút.
(function () {
  var form=document.querySelector('form[data-order-form]'), box=form && form.querySelector('[data-lead-pick]');
  if (!box) return;
  window.tdLeadState=function () {
    var auto=form.dataset.returning==='1' && !form.hasAttribute('data-walk-in') && !box.querySelector('[name=lead_source]').value;
    var tag=box.querySelector('[data-lead-auto]'), hint=box.querySelector('[data-lead-hint]');
    if (tag) tag.hidden=!auto; if (hint) hint.hidden=auto;
  };
})();
