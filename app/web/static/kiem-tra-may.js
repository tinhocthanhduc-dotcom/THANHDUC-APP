// Kiểm tra máy (mẫu M3 14/11/2026): tick phương án là app tự chọn cấp (0 chính → C1, 1 → C2, từ 2 → C3); chọn cấp khác thì hiện ô lý do.
// Mẫu K1 15/11/2026: đổi model là dịch vụ của nhóm máy lên đầu ngay, thêm dòng linh kiện, khung tóm tắt bên phải cập nhật theo lựa chọn.
(function () {
  var form = document.querySelector('[data-rq-form]');
  if (!form) return;
  var sum = form.querySelector('[data-ktm-sum]'), sumModel = form.querySelector('[data-ktm-sum-model]');
  var partNames = {}, partStock = {};
  document.querySelectorAll('#ktm-part-list option').forEach(function (o) {
    partNames[o.value.toUpperCase()] = o.textContent; partStock[o.value.toUpperCase()] = Number(o.dataset.stock || 0);
  });
  // TUẤN 17/11/2026: kho chọn gói + linh kiện, app tự hiện giờ công (giờ chuẩn theo cấp), còn/thiếu linh kiện, ngày xong dự kiến.
  var planBox = form.querySelector('[data-ktm-plan]');
  function addWorkDays(d, n) { while (n > 0) { d.setDate(d.getDate() + 1); if (d.getDay() !== 0) n--; } return d; }
  function plan() {
    if (!planBox) return;
    var hours = 0, need = {}, any = false;
    form.querySelectorAll('[data-rq-svc]').forEach(function (box) {
      if (!box.querySelector('[data-rq-on]').checked) return;
      any = true;
      var cap = box.querySelector('[data-rq-cap]:checked'), h = (box.dataset.hours || '').split(' ');
      if (cap) hours += Number(h[Number(cap.value) - 1] || 0);
      box.querySelectorAll('.ktm-part').forEach(function (row) {
        var code = (row.querySelector('[data-ktm-code]').value || '').trim().toUpperCase();
        if (code) need[code] = (need[code] || 0) + Math.max(1, parseInt(row.querySelector('input[name^="sl_"]').value, 10) || 1);
      });
    });
    var missing = Object.keys(need).filter(function (c) { return (partStock[c] || 0) < need[c]; });
    planBox.querySelector('[data-ktm-hours]').textContent = !any ? '—' : hours ? String(Math.round(hours * 10) / 10).replace('.', ',') + ' giờ' : 'chưa có giờ chuẩn';
    planBox.querySelector('[data-ktm-stock]').textContent = !Object.keys(need).length ? '—' : missing.length ?
      'Thiếu ' + missing.map(function (c) { return (partNames[c] || c).split(' · ')[0]; }).join(', ') : 'Kho đủ';
    planBox.querySelector('[data-ktm-stock]').classList.toggle('ktm-short', missing.length > 0);
    var eta = addWorkDays(new Date(planBox.dataset.today + 'T00:00:00'), Math.max(1, Math.ceil(hours / 8)) + (missing.length ? 1 : 0));
    planBox.querySelector('[data-ktm-eta]').textContent = any ? ('0' + eta.getDate()).slice(-2) + '/' + ('0' + (eta.getMonth() + 1)).slice(-2) : '—';
  }

  function el(tag, cls, text) { var x = document.createElement(tag); if (cls) x.className = cls; if (text) x.textContent = text; return x; }

  function summary() {
    if (!sum) return;
    sum.textContent = '';
    form.querySelectorAll('[data-rq-svc]').forEach(function (box) {
      if (!box.querySelector('[data-rq-on]').checked) return;
      var cap = box.querySelector('[data-rq-cap]:checked');
      var parts = [].filter.call(box.querySelectorAll('[data-ktm-code]'), function (i) { return i.value.trim(); }).length;
      var li = el('li');
      li.appendChild(el('b', '', box.querySelector('.ktm-svc-head b').textContent));
      var bits = [cap ? cap.dataset.label : 'chưa chọn cấp'];
      if (box.querySelector('[data-ktm-ch]').checked) bits.push('chính hãng');
      if (parts) bits.push(parts + ' linh kiện');
      li.appendChild(el('small', '', bits.join(' · ')));
      sum.appendChild(li);
    });
    if (!sum.children.length) sum.appendChild(el('li', 'mu', 'Chưa chọn dịch vụ'));
    plan();
  }

  form.querySelectorAll('[data-rq-svc]').forEach(function (box) {
    var caps = box.querySelectorAll('[data-rq-cap]'), reason = box.querySelector('[data-rq-reason]');
    var text = box.querySelector('[data-rq-auto-text]'), tag = box.querySelector('[data-ktm-tag]'), touched = false;
    function auto() {
      var n = box.querySelectorAll('input[data-main]:checked').length;
      return n === 0 ? 1 : n === 1 ? 2 : 3;
    }
    function picked() {
      var c = box.querySelector('[data-rq-cap]:checked');
      return c ? Number(c.value) : 0;
    }
    function sync() {
      var a = auto();
      if (!touched || !picked()) caps.forEach(function (c) { c.checked = Number(c.value) === a; });
      if (text) text.textContent = '· app tính cấp ' + a;
      reason.hidden = picked() === a;
      var input = reason.querySelector('input');
      if (input) input.required = !reason.hidden && box.querySelector('[data-rq-on]').checked;
      var c = box.querySelector('[data-rq-cap]:checked');
      if (tag) tag.textContent = c ? c.dataset.label : '';
    }
    if (picked() && picked() !== auto()) touched = true;
    box.addEventListener('change', function (e) {
      if (e.target.matches('[data-rq-cap]')) touched = true;
      sync();
      summary();
    });
    sync();

    // Linh kiện: hiện tên hàng dưới mã, nút thêm dòng (bản không JS vẫn có một dòng trống).
    var list = box.querySelector('[data-ktm-parts]'), add = box.querySelector('[data-ktm-add]');
    function showName(input) {
      var name = input.parentNode.querySelector('[data-ktm-pname]');
      if (name) name.textContent = partNames[input.value.trim().toUpperCase()] || '';
    }
    list.querySelectorAll('[data-ktm-code]').forEach(showName);
    list.addEventListener('input', function (e) {
      if (e.target.matches('[data-ktm-code]')) { showName(e.target); summary(); } else if (e.target.matches('input[name^="sl_"]')) plan();
    });
    if (add) {
      add.hidden = false;
      add.addEventListener('click', function () {
        var row = list.lastElementChild.cloneNode(true);
        row.querySelector('[data-ktm-code]').value = '';
        row.querySelector('input[inputmode]').value = '1';
        row.querySelector('[data-ktm-pname]').textContent = '';
        list.appendChild(row);
        row.querySelector('[data-ktm-code]').focus();
      });
    }
  });

  // Mẫu K2 15/11/2026 (TUẤN: "làm dấu sổ xuống chọn cho dịch vụ cần làm"): chọn dịch vụ ở ô xổ xuống,
  // dịch vụ đã chọn hiện thành hàng (theo thứ tự chọn), nút Bỏ để bỏ. Ô xổ xuống chỉ còn dịch vụ chưa chọn.
  var pick = form.querySelector('[data-ktm-pick]'), list = form.querySelector('[data-ktm-main]');
  var empty = form.querySelector('[data-ktm-empty]');
  var ogMain = form.querySelector('[data-ktm-og-main]'), ogOther = form.querySelector('[data-ktm-og-other]');
  function boxOf(id) { return form.querySelector('[data-rq-svc] [data-rq-on][value="' + id + '"]'); }
  function refresh() {
    var n = 0;
    form.querySelectorAll('[data-rq-on]').forEach(function (c) {
      var on = c.checked;
      if (on) n++;
      var opt = pick && pick.querySelector('option[value="' + c.value + '"]');
      if (opt) { opt.hidden = on; opt.disabled = on; }
    });
    if (empty) empty.hidden = n > 0;
    [ogMain, ogOther].forEach(function (g) {
      if (g) g.hidden = ![].some.call(g.querySelectorAll('option'), function (o) { return !o.disabled; });
    });
    summary();
  }
  if (pick) {
    form.classList.add('ktm-js');
    pick.addEventListener('change', function () {
      var c = boxOf(pick.value);
      pick.value = '';
      if (!c) return;
      var box = c.closest('[data-rq-svc]');
      c.checked = true;
      list.appendChild(box);  // thứ tự chọn = thứ tự gửi điều phối
      c.dispatchEvent(new Event('change', { bubbles: true }));
      refresh();
      try { box.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (e) { box.scrollIntoView(); }
    });
    form.addEventListener('click', function (e) {
      var del = e.target.closest('[data-ktm-del]');
      if (!del) return;
      var c = del.closest('[data-rq-svc]').querySelector('[data-rq-on]');
      c.checked = false;
      c.dispatchEvent(new Event('change', { bubbles: true }));
      refresh();
    });
  }

  // Model: dịch vụ có giá cho nhóm/model đó lên nhóm đầu của ô chọn; model không có trong bảng giá thì cảnh báo vàng.
  var model = form.querySelector('[data-ktm-model]'), group = form.querySelector('[data-ktm-group]');
  var warn = form.querySelector('[data-ktm-model-warn]');
  var models = {};
  document.querySelectorAll('#ktm-models option').forEach(function (o) {
    models[o.value.replace(/\s+/g, ' ').trim().toLowerCase()] = { g: o.dataset.g, m: o.dataset.m, name: o.textContent };
  });
  function regroup() {
    var typed = model.value.replace(/\s+/g, ' ').trim();
    var hit = models[typed.toLowerCase()];
    if (sumModel) sumModel.textContent = typed || '—';
    if (warn) warn.hidden = !!hit || !typed;
    if (group) {
      group.classList.toggle('none', !hit);
      group.textContent = '';
      if (hit) { group.appendChild(document.createTextNode('Nhóm: ')); group.appendChild(el('b', '', hit.name)); }
      else group.textContent = 'Chưa có trong bảng giá';
    }
    if (!ogMain || !ogOther) return;
    var all = [].slice.call(ogMain.querySelectorAll('option')).concat([].slice.call(ogOther.querySelectorAll('option')));
    all.forEach(function (o) {
      var keys = (o.dataset.priced || '').split(' ');
      (!hit || keys.indexOf(hit.g) >= 0 || keys.indexOf(hit.m) >= 0 ? ogMain : ogOther).appendChild(o);
    });
    strict(hit);
    refresh();
  }
  // TUẤN 06/12/2026: máy đã rõ nhóm thì chỉ cho chọn dịch vụ của nhóm đó (máy phun không thấy cụm sấy, cụm quang của laser).
  // Model chưa có trong bảng giá, hoặc nhóm chưa có gói nào: hiện mọi dịch vụ. Gỡ hẳn khỏi ô chọn vì iPhone bỏ qua hidden trên option.
  function strict(hit) {
    if (!pick || !ogMain || !ogOther) return;
    var only = !!hit && ogMain.querySelector('option') !== null;
    ogMain.label = hit ? 'Dịch vụ của nhóm máy này' : 'Tất cả dịch vụ (model chưa có trong bảng giá)';
    if (only && ogOther.parentNode === pick) pick.removeChild(ogOther);
    else if (!only && ogOther.parentNode !== pick) pick.appendChild(ogOther);
  }
  if (model) {
    model.addEventListener('change', regroup);
    model.addEventListener('input', regroup);
    regroup();
  }
  refresh();
  summary();
})();
