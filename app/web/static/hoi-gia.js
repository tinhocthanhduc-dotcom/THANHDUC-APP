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
        // Bản 3 đợt 2: mỗi máy có slot riêng (m0_group, m0_chips, m0_result…) + phụ phí chung (trip).
        box.querySelectorAll('[data-part]').forEach(function (part) {
          var slot = form.querySelector('[data-slot="' + part.dataset.part + '"]');
          if (slot) slot.innerHTML = part.innerHTML;
        });
        var t = box.querySelector('[data-part=text]');
        if (t && edited.value !== '1') text.value = t.value;
      })
      .catch(function () {});
  }
  form.addEventListener('change', function (event) {
    var n = (event.target.name || '').replace(/^m\d+_/, '');
    if (n === 'noi') {
      // TUẤN 23/12/2026: đổi nơi sửa thì ô giá đang bật chuyển theo (Tại cửa hàng ⇄ Tận nơi), giữ ô Chính hãng.
      var from = event.target.value === 'TAN_NOI' ? ':1' : ':2', to = from === ':1' ? ':2' : ':1';
      form.querySelectorAll('input[name$="cap"]:checked').forEach(function (cb) {
        if (cb.value.slice(-2) !== from) return;
        var other = form.querySelector('input[name="' + cb.name + '"][value="' + cb.value.slice(0, -2) + to + '"]');
        if (!other) return;
        cb.checked = false;
        other.checked = true;
      });
    }
    if (n === 'ht' || n === 'ht_khac' || n === 'noi' || n === 'model' || n === 'sl') refresh();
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
  // Hạng mục ngoài bảng giá (mỗi máy): thêm dòng, tối đa data-max.
  form.addEventListener('click', function (event) {
    var add = event.target.closest('[data-hg-cust-add]');
    if (!add) return;
    var custBox = add.closest('[data-hg-customs]');
    var list = custBox.querySelector('[data-hg-cust-list]'), rows = list.querySelectorAll('[data-hg-cust]');
    var max = parseInt(custBox.dataset.max, 10) || 5;
    if (rows.length >= max) return;
    var row = rows[rows.length - 1].cloneNode(true);
    row.querySelectorAll('input').forEach(function (el) { el.value = ''; });
    list.appendChild(row);
    row.querySelector('input').focus();
    if (rows.length + 1 >= max) add.hidden = true;
  });
  form.addEventListener('input', function (event) {
    if (!event.target.matches('[data-hg-model]')) return;
    clearTimeout(timer); timer = setTimeout(refresh, 400);
  });
  // Bản 3 đợt 2 (mẫu duyệt 22/12/2026): + Thêm máy / Bỏ máy; mỗi máy tiền tố m{i}_ riêng.
  var machines = form.querySelector('[data-hg-machines]'), tpl = form.querySelector('[data-hg-machine-tpl]');
  var addMachine = form.querySelector('[data-hg-add-machine]');
  function renumber() {
    var list = machines.querySelectorAll('[data-hg-machine]');
    list.forEach(function (m, k) {
      m.querySelector('[data-hg-mno]').textContent = 'Máy ' + (k + 1);
      m.querySelector('[data-hg-del-machine]').hidden = list.length < 2;
    });
    addMachine.hidden = list.length >= (parseInt(machines.dataset.max, 10) || 6);
  }
  if (machines && tpl && addMachine) {
    addMachine.addEventListener('click', function () {
      var used = [].map.call(machines.querySelectorAll('[data-hg-machine]'), function (m) { return parseInt(m.dataset.p.slice(1), 10); });
      var i = used.length ? Math.max.apply(null, used) + 1 : 0;
      var holder = document.createElement('div');
      holder.innerHTML = tpl.innerHTML.split('__I__').join(String(i));
      var block = holder.firstElementChild;
      machines.appendChild(block);
      renumber();
      block.querySelector('[data-hg-model]').focus();
    });
    form.addEventListener('click', function (event) {
      var del = event.target.closest('[data-hg-del-machine]');
      if (!del || machines.querySelectorAll('[data-hg-machine]').length < 2) return;
      del.closest('[data-hg-machine]').remove();
      renumber();
      refresh();
    });
    renumber();
  }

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
