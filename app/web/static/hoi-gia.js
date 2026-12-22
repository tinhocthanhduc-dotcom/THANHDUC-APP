// Báo giá nhanh (mẫu B1 14/11/2026): đổi model / hiện tượng / nơi sửa là tính lại giá; tìm khách; sao chép tin.
(function () {
  function copyText(area) {
    var text = area.value;
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text).catch(function () { fallback(area); });
    fallback(area);
  }
  function fallback(area) {
    area.focus(); area.select();
    try { document.execCommand('copy'); } catch (e) {}
  }
  // Màn chi tiết: chỉ sao chép (không lưu trạng thái).
  document.querySelectorAll('[data-hg-copy-only]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var area = btn.form.querySelector('[data-hg-text]');
      copyText(area); btn.textContent = 'Đã sao chép ✓';
    });
  });

  var form = document.querySelector('[data-hg-form]');
  if (!form) return;
  var text = form.querySelector('[data-hg-text]'), edited = form.querySelector('[data-hg-edited]');
  var reset = form.querySelector('[data-hg-reset]'), seq = 0, timer = null;

  // Nút Sao chép: chép ngay trong lúc bấm (trình duyệt chỉ cho chép khi người dùng bấm), rồi gửi form để lưu.
  var copyBtn = form.querySelector('[data-hg-copy]');
  if (copyBtn) copyBtn.addEventListener('click', function () { if (text.value.trim()) copyText(text); });

  text.addEventListener('input', function () { edited.value = '1'; reset.hidden = false; });
  form.querySelector('[data-hg-reset-btn]').addEventListener('click', function () { edited.value = ''; reset.hidden = true; refresh(); });

  // Bản 2 (mẫu HG2 duyệt 14/11/2026): gửi cả lựa chọn ô cấp, giá giám đốc sửa, hạng mục ngoài bảng giá, cách ghi tin.
  var SKIP = {text: 1, csrf: 1, form_key: 1, next: 1, text_edited: 1};
  function params() {
    var data = new URLSearchParams();
    new FormData(form).forEach(function (value, name) { if (!SKIP[name]) data.append(name, value); });
    return data;
  }
  function refreshText() {
    if (edited.value === '1') return;
    var current = ++seq;
    fetch(form.dataset.preview + '?' + params().toString(), {credentials: 'same-origin'})
      .then(function (r) { if (!r.ok) throw new Error(); return r.text(); })
      .then(function (html) {
        if (current !== seq) return;
        var box = document.createElement('div'); box.innerHTML = html;
        var t = box.querySelector('[data-part=text]');
        if (t && edited.value !== '1') text.value = t.value;
      })
      .catch(function () {});
  }
  function refresh() {
    var current = ++seq;
    fetch(form.dataset.preview + '?' + params().toString(), {credentials: 'same-origin'})
      .then(function (r) { if (!r.ok) throw new Error(); return r.text(); })
      .then(function (html) {
        if (current !== seq) return;
        var box = document.createElement('div'); box.innerHTML = html;
        ['group', 'chips', 'result'].forEach(function (name) {
          var part = box.querySelector('[data-part=' + name + ']'), slot = form.querySelector('[data-slot=' + name + ']');
          if (part && slot) slot.innerHTML = part.innerHTML;
        });
        var t = box.querySelector('[data-part=text]');
        if (t && edited.value !== '1') text.value = t.value;
      })
      .catch(function () {});
  }
  form.addEventListener('change', function (event) {
    var n = event.target.name || '';
    if (n === 'ht' || n === 'noi' || n === 'model') refresh();
    else if (n === 'cap' || n === 'cach' || n === 'ghi_chu_in' || /^(gia|hm|ten|mt|bh|pten|pgia)_/.test(n)) {
      if (n === 'cap') event.target.closest('.hg-cb').classList.toggle('on', event.target.checked);
      refreshText();
    }
  });
  // Bản 3 đợt 1 (mẫu duyệt 22/12/2026): ✎ mở khung sửa dòng, Bỏ/Bật lại, ↑ ↓ đổi thứ tự, Về mặc định.
  form.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-hg-edit],[data-hg-done],[data-hg-hide],[data-hg-up],[data-hg-down],[data-hg-default]');
    if (!btn) return;
    var line = btn.closest('[data-hg-line]');
    if (!line) return;
    var panel = line.querySelector('[data-hg-ed]');
    if (btn.hasAttribute('data-hg-edit')) {
      panel.hidden = !panel.hidden;
      if (!panel.hidden) { var first = panel.querySelector('input:not([type=hidden])'); if (first) first.focus(); }
      return;
    }
    if (btn.hasAttribute('data-hg-done')) { panel.hidden = true; return; }
    if (btn.hasAttribute('data-hg-hide')) {
      var an = line.querySelector('[data-hg-an]'), off = an.value !== '1';
      an.value = off ? '1' : '';
      line.classList.toggle('hg-hidden', off);
      btn.textContent = off ? 'Bật lại' : 'Bỏ';
    } else if (btn.hasAttribute('data-hg-up')) {
      var prev = line.previousElementSibling;
      if (prev && prev.hasAttribute('data-hg-line')) line.parentNode.insertBefore(line, prev);
      btn.focus();
    } else if (btn.hasAttribute('data-hg-down')) {
      var next = line.nextElementSibling;
      if (next && next.hasAttribute('data-hg-line')) line.parentNode.insertBefore(next, line);
      btn.focus();
    } else if (btn.hasAttribute('data-hg-default')) {
      line.querySelectorAll('[data-hg-def]').forEach(function (el) { el.value = ''; });
      line.querySelectorAll('[data-hg-base-for]').forEach(function (el) {
        var price = form.querySelector('[name="' + el.dataset.hgBaseFor + '"]');
        if (price) price.value = el.value;
      });
    }
    refreshText();
  });
  // Hạng mục ngoài bảng giá: thêm dòng, tối đa data-max.
  var custBox = form.querySelector('[data-hg-customs]');
  if (custBox) custBox.querySelector('[data-hg-cust-add]').addEventListener('click', function (event) {
    var list = custBox.querySelector('[data-hg-cust-list]'), rows = list.querySelectorAll('[data-hg-cust]');
    var max = parseInt(custBox.dataset.max, 10) || 5;
    if (rows.length >= max) return;
    var row = rows[rows.length - 1].cloneNode(true);
    row.querySelectorAll('input').forEach(function (el) { el.value = ''; });
    list.appendChild(row);
    row.querySelector('input').focus();
    if (rows.length + 1 >= max) event.currentTarget.hidden = true;
  });
  form.querySelector('[data-hg-model]').addEventListener('input', function () {
    clearTimeout(timer); timer = setTimeout(refresh, 400);
  });

  // Khách (không bắt buộc): gõ tìm, bấm chọn.
  var find = form.querySelector('[data-hg-find]'), options = form.querySelector('[data-hg-options]');
  var khach = form.querySelector('[data-hg-khach]'), picked = form.querySelector('[data-hg-picked]');
  var warn = form.querySelector('[data-hg-warn]');
  var findSeq = 0, findTimer = null;
  find.addEventListener('input', function () {
    clearTimeout(findTimer);
    var q = find.value.trim();
    if (q.length < 2) { options.replaceChildren(); return; }
    findTimer = setTimeout(function () {
      var current = ++findSeq;
      fetch(find.dataset.hgFind + '?' + new URLSearchParams({q: q}), {credentials: 'same-origin'})
        .then(function (r) { if (!r.ok) throw new Error(); return r.text(); })
        .then(function (html) { if (current === findSeq) options.innerHTML = html; })
        .catch(function () {});
    }, 250);
  });
  find.addEventListener('keydown', function (e) { if (e.key === 'Enter') e.preventDefault(); });
  options.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-service-customer]');
    if (!btn) return;
    khach.value = btn.dataset.serviceCustomer;
    form.querySelector('[data-hg-picked-name]').textContent = btn.dataset.serviceCustomer + ' · ' + btn.dataset.label;
    picked.hidden = false; find.hidden = true; find.value = ''; options.replaceChildren();
    // Đợt 3 rà soát: nhắc nếu khách đang có báo giá sửa chờ trả lời (không chặn).
    if (warn) {
      var code = khach.value;
      fetch(warn.dataset.hgWarn + '?' + new URLSearchParams({khach: code}), {credentials: 'same-origin'})
        .then(function (r) { if (!r.ok) throw new Error(); return r.text(); })
        .then(function (html) { if (khach.value === code) warn.innerHTML = html; })
        .catch(function () {});
    }
  });
  form.querySelector('[data-hg-unpick]').addEventListener('click', function () {
    khach.value = ''; picked.hidden = true; find.hidden = false; find.focus();
    if (warn) warn.replaceChildren();
  });
})();
