// Quầy nhận máy (mẫu TUẤN duyệt 31/12/2026): nút gõ nhanh lỗi/tình trạng, danh sách việc còn thiếu,
// chặn bấm Nhận máy khi còn thiếu và chỉ thẳng ô cần làm (thay thông báo "Vui lòng chọn một mục" của trình duyệt).
(function() {
  var form = document.querySelector('[data-qm-form]');
  if (!form) return;
  function q(sel) { return form.querySelector(sel); }
  function all(sel) { return Array.prototype.slice.call(form.querySelectorAll(sel)); }
  function val(name) { var el = q('[name=' + name + ']'); return el ? el.value.trim() : ''; }

  // Nút gõ nhanh: bấm thêm cụm chữ vào ô, bấm lại thì bỏ.
  function parts(text) { return text.split(/\s*,\s*/).map(function(s) { return s.trim(); }).filter(Boolean); }
  function syncChips(box) {
    var area = box.parentNode.querySelector('textarea');
    var have = parts(area.value).map(function(s) { return s.toLowerCase(); });
    box.querySelectorAll('[data-qm-add]').forEach(function(b) {
      var on = have.indexOf(b.dataset.qmAdd.toLowerCase()) >= 0;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  form.addEventListener('click', function(event) {
    var b = event.target.closest('[data-qm-add]');
    if (!b) return;
    var box = b.closest('[data-qm-fill]'), area = box.parentNode.querySelector('textarea');
    var list = parts(area.value), word = b.dataset.qmAdd, i = list.map(function(s) { return s.toLowerCase(); }).indexOf(word.toLowerCase());
    if (i >= 0) list.splice(i, 1); else list.push(word);
    area.value = list.join(', ');
    syncChips(box); update();
  });

  // Phụ kiện: "Không kèm gì" không đi cùng phụ kiện khác (máy chủ cũng chặn).
  form.addEventListener('change', function(event) {
    var el = event.target;
    if (el.name === 'accessories' && el.checked) {
      all('[name=accessories]').forEach(function(o) { if (o !== el && ((el.value === 'KHONG_CO') !== (o.value === 'KHONG_CO'))) o.checked = false; });
    }
  });

  function machine() {
    var mode = q('[name=create_machine]:checked');
    if (mode && mode.value === '1') {
      var s = val('new_serial'), m = val('new_product_q');
      return {ok: !!(s && m), text: (m || 'Máy mới') + (s ? ' · ' + s : ''), why: !s ? 'serial máy mới' : 'model máy mới', label: 'Máy mới'};
    }
    var pick = q('input[type=radio][name=serial]:checked');
    if (pick) { var b = pick.closest('label').querySelector('b'); return {ok: true, text: (b ? b.textContent + ' · ' : '') + pick.value, label: (b ? b.textContent : pick.value)}; }
    return {ok: false, text: '—', why: 'chọn máy khách mang tới'};
  }
  function checks() {
    var acc = all('[name=accessories]:checked').map(function(o) { return o.value; });
    var photo = q('input[type=file][name=photo]');
    var m = machine();
    return [
      {key: 'customer', ok: !!val('customer_code') && !!(q('[data-picked-label]') && q('[data-picked-label]').textContent.trim()), why: 'chọn khách hàng'},
      {key: 'machine', ok: m.ok, why: m.why, m: m},
      {key: 'symptom', ok: val('symptom').length >= 3, why: 'ghi lỗi khách báo'},
      {key: 'condition', ok: acc.length > 0 && !!val('condition_note') && (acc.indexOf('KHAC') < 0 || !!val('accessories_note')),
       why: !acc.length ? 'chọn phụ kiện kèm theo (hoặc Không kèm gì)' : acc.indexOf('KHAC') >= 0 && !val('accessories_note') ? 'ghi chú phụ kiện Khác' : 'ghi tình trạng bên ngoài'},
      {key: 'photo', ok: !!(photo && photo.files && photo.files.length), why: 'chụp ảnh máy lúc nhận'}
    ];
  }
  function update() {
    var list = checks(), missing = list.filter(function(c) { return !c.ok; });
    list.forEach(function(c) {
      var li = q('[data-qm-check=' + c.key + ']'); if (li) li.dataset.ok = c.ok ? '1' : '0';
      var tag = q('[data-qm-ok=' + c.key + ']');
      if (tag) { tag.hidden = !c.ok; if (c.key === 'machine' && c.ok) tag.textContent = '✓ ' + c.m.label; }
    });
    var sum = q('[data-qm-sum=machine]'); if (sum) sum.textContent = list[1].m.text;
    var cus = q('[data-qm-sum=customer]'), label = q('[data-picked-label]');
    if (cus) cus.textContent = (label && label.textContent.trim()) || '—';
    var miss = q('[data-qm-missing]');
    if (miss && !miss.hidden) miss.textContent = missing.length ? 'Còn thiếu: ' + missing.map(function(c) { return c.why; }).join(', ') + '.' : '';
    if (miss && !missing.length) miss.hidden = true;
    return missing;
  }
  form.addEventListener('input', update);
  form.addEventListener('change', function() { setTimeout(update, 0); });
  var choices = q('[data-service-choices]');
  if (choices) new MutationObserver(function() { setTimeout(update, 0); }).observe(choices, {childList: true});
  var label = q('[data-picked-label]');
  if (label) new MutationObserver(update).observe(label, {childList: true, characterData: true, subtree: true});

  form.addEventListener('submit', function(event) {
    var missing = update();
    if (!missing.length) return;
    event.preventDefault(); event.stopImmediatePropagation();
    var miss = q('[data-qm-missing]');
    miss.hidden = false; miss.textContent = 'Còn thiếu: ' + missing.map(function(c) { return c.why; }).join(', ') + '.';
    var sec = q('[data-qm-sec=' + missing[0].key + ']') || (missing[0].key === 'photo' ? q('[data-photo-pick-box]') : null);
    if (missing[0].key === 'photo') sec = q('[data-photo-pick-box]') || sec;
    if (sec) {
      sec.classList.add('qm-need'); setTimeout(function() { sec.classList.remove('qm-need'); }, 2400);
      sec.scrollIntoView({behavior: 'smooth', block: 'center'});
    }
  }, true);
  form.querySelectorAll('[data-qm-fill]').forEach(syncChips);
  update();
})();
