// Nút + màn thợ: thợ tự tạo phiếu phát sinh (TUẤN duyệt mẫu 05/12/2026).
// Tìm khách có trong app hoặc tạo nhanh, nạp máy của khách, đủ 6 mục mới mở nút vuốt, GPS lấy khi mở màn, nháp lưu trên máy.
(function () {
  var form = document.querySelector('[data-tpm]');
  if (!form) return;
  var $ = function (sel, root) { return (root || form).querySelector(sel); };
  var code = $('[data-tpm-code]'), q = $('[data-tpm-q]'), results = $('[data-tpm-results]');
  var picked = $('[data-tpm-picked]'), search = $('[data-tpm-search]');
  var machines = $('[data-tpm-machines]'), newm = $('[data-tpm-newm]');
  var siteWrap = $('[data-tpm-site-wrap]'), site = $('[data-tpm-site]');
  var photo = $('[data-tpm-photo]'), submit = $('[data-tpm-submit]');
  var sheet = document.querySelector('[data-tpm-sheet]');
  var DRAFT = 'tpm-nhap';

  // GPS: không chặn thợ, có thì ghi kèm phiếu.
  if (navigator.geolocation) {
    navigator.geolocation.getCurrentPosition(function (pos) {
      $('[data-gps-lat]').value = pos.coords.latitude.toFixed(6);
      $('[data-gps-lng]').value = pos.coords.longitude.toFixed(6);
      $('[data-gps-accuracy]').value = Math.round(pos.coords.accuracy || 0);
    }, function () {}, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  }

  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }

  function chooseCustomer(c, keepSerial) {
    code.value = c.code;
    $('[data-tpm-name]').textContent = c.name;
    $('[data-tpm-sub]').textContent = c.sub || '';
    picked.hidden = false; search.hidden = true;
    loadMachines(c.code, keepSerial);
    check(); save();
  }

  $('[data-tpm-change]').addEventListener('click', function () {
    code.value = ''; picked.hidden = true; search.hidden = false;
    machines.innerHTML = ''; machines.appendChild(el('span', 'hint', 'Chọn khách trước.'));
    siteWrap.hidden = true; site.innerHTML = ''; newm.hidden = true;
    q.focus(); check(); save();
  });

  var timer = null, seq = 0;
  q.addEventListener('input', function () {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var text = q.value.trim(), my = ++seq;
      if (text.length < 2) { results.innerHTML = ''; return; }
      fetch('/tho/phieu-moi/tim-khach?q=' + encodeURIComponent(text), { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (my !== seq) return;
          results.innerHTML = '';
          if (!data.rows.length) results.appendChild(el('p', 'hint', 'Không thấy khách. Bấm + Tạo mới khách.'));
          data.rows.forEach(function (c) {
            var b = el('button', 'tpm-hit'); b.type = 'button';
            b.appendChild(el('b', '', c.name)); b.appendChild(el('small', '', c.sub));
            b.addEventListener('click', function () { chooseCustomer(c); });
            results.appendChild(b);
          });
        }).catch(function () {});
    }, 250);
  });

  function machineChip(value, label) {
    var lab = el('label', 'chip'), inp = el('input'), span = el('span', '', label);
    inp.type = 'radio'; inp.name = 'serial'; inp.value = value;
    lab.appendChild(inp); lab.appendChild(span);
    return lab;
  }

  function loadMachines(customer, keepSerial) {
    var want = keepSerial || machines.dataset.selected || '';
    machines.innerHTML = ''; machines.appendChild(el('span', 'hint', 'Đang tải máy…'));
    fetch('/tho/phieu-moi/may?khach=' + encodeURIComponent(customer), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        machines.innerHTML = '';
        data.machines.forEach(function (m) { machines.appendChild(machineChip(m.serial, (m.name ? m.name + ' · ' : '') + m.serial)); });
        machines.appendChild(machineChip('__MOI__', '+ Máy mới'));
        machines.querySelectorAll('input').forEach(function (i) { if (i.value === want) i.checked = true; });
        site.innerHTML = '';
        if (data.sites.length > 1) {
          site.appendChild(el('option', '', 'Địa chỉ chính của khách')).value = '';
          data.sites.forEach(function (s) { var o = el('option', '', s.name + (s.address ? ' · ' + s.address : '')); o.value = s.id; site.appendChild(o); });
          siteWrap.hidden = false;
        } else {
          if (data.sites.length === 1) { var o = el('option', '', data.sites[0].name); o.value = data.sites[0].id; site.appendChild(o); }
          siteWrap.hidden = true;
        }
        newm.hidden = !$('input[name=serial][value="__MOI__"]:checked');
        machines.dataset.selected = '';
        check();
      }).catch(function () { machines.innerHTML = ''; machines.appendChild(el('span', 'hint', 'Không tải được máy, thử lại.')); });
  }

  machines.addEventListener('change', function () {
    newm.hidden = !$('input[name=serial][value="__MOI__"]:checked');
  });

  photo.addEventListener('change', function () {
    var ok = photo.files && photo.files.length;
    $('[data-tpm-photo-label]').textContent = ok ? 'Đã chụp 1 ảnh · bấm để chụp lại' : 'Chụp ảnh máy / hộp mực (bắt buộc)';
    $('[data-tpm-photo-box]').classList.toggle('on', !!ok);
  });

  function has(sel) { return !!$(sel); }
  function check() {
    var serial = $('input[name=serial]:checked');
    var newOk = !!($('[name=new_model]').value.trim() && ($('[name=new_serial]').value.trim() || $('[name=no_serial]').checked));
    var kind = $('input[name=kind]:checked');
    // Mực định kỳ (12/12) và Sửa tại chỗ (18/12/2026: nạp hộp mực lấy liền, gắn mực, vệ sinh) không bắt chọn máy;
    // đã chọn Máy mới thì vẫn phải ghi đủ, lỡ bấm + Máy mới mà để trống thì coi như không chọn máy.
    var ink = !!(kind && (kind.value === 'MUC_DINH_KY' || kind.value === 'SUA_TAI_CHO'));
    var blankNew = !$('[name=new_model]').value.trim() && !$('[name=new_serial]').value.trim();
    var machineOk = serial ? (serial.value !== '__MOI__' || newOk || (ink && blankNew)) : ink;
    $('[data-tpm-machine-opt]').hidden = !ink;
    // Khách mang tới (TUẤN 17/12/2026): ghi phụ kiện + tình trạng như nhận tại quầy, không hỏi khách đến từ.
    var walkIn = !!(kind && kind.value === 'KHACH_TOI');
    $('[data-tpm-walkin]').hidden = !walkIn;
    $('[data-tpm-source]').hidden = walkIn;
    document.querySelector('#tpm-checks [data-label="khách đến từ"]').hidden = walkIn;
    document.querySelector('#tpm-checks [data-label="tình trạng"]').hidden = !walkIn;
    var states = {
      'khách': !!code.value,
      'máy': !!machineOk,
      'loại việc': has('input[name=kind]:checked'),
      'lỗi': has('input[name=fault]:checked') || $('[data-tpm-note]').value.trim().length >= 3,
      'khách đến từ': walkIn || has('input[name=lead_source]:checked'),
      'tình trạng': !walkIn || (has('input[name=accessories]:checked') && $('[data-tpm-cond]').value.trim().length > 0),
      'ảnh': !!(photo.files && photo.files.length)
    };
    var all = true;
    document.querySelectorAll('#tpm-checks [data-check]').forEach(function (li) {
      var ok = states[li.dataset.label]; li.dataset.ok = ok ? '1' : '0'; if (!ok) all = false;
    });
    submit.disabled = !all;
  }
  // Đang gõ (bàn phím iPhone mở): thanh vuốt về cuối form, không nổi đè lên danh sách khách (TUẤN 12/12/2026).
  var typingTimer = null;
  function isTyping(x) { return x && /^(INPUT|TEXTAREA|SELECT)$/.test(x.tagName) && !/^(radio|checkbox|file|button|submit)$/.test(x.type || ''); }
  form.addEventListener('focusin', function (e) { if (isTyping(e.target)) { clearTimeout(typingTimer); form.classList.add('tpm-typing'); } });
  form.addEventListener('focusout', function () {
    clearTimeout(typingTimer);
    typingTimer = setTimeout(function () { if (!isTyping(document.activeElement) || !form.contains(document.activeElement)) form.classList.remove('tpm-typing'); }, 150);
  });
  form.addEventListener('change', function () { check(); save(); });
  form.addEventListener('input', function () { check(); save(); });

  // Nháp trên máy: mất sóng hay có cuộc gọi vẫn còn (ảnh phải chụp lại).
  function save() {
    try {
      var d = { customer: code.value ? { code: code.value, name: $('[data-tpm-name]').textContent, sub: $('[data-tpm-sub]').textContent } : null,
                fields: {} };
      Array.prototype.forEach.call(form.elements, function (x) {
        if (!x.name || x.type === 'file' || x.type === 'hidden' || /^(csrf|form_key)$/.test(x.name)) return;
        if (x.type === 'radio' || x.type === 'checkbox') { if (x.checked) (d.fields[x.name] = d.fields[x.name] || []).push(x.value); }
        else d.fields[x.name] = x.value;
      });
      localStorage.setItem(DRAFT, JSON.stringify(d));
    } catch (e) {}
  }
  function restore() {
    if (code.value) { loadMachines(code.value); return; }  // trang vẽ lại sau lỗi: dùng dữ liệu máy chủ
    var d; try { d = JSON.parse(localStorage.getItem(DRAFT) || 'null'); } catch (e) { d = null; }
    if (!d) return;
    Object.keys(d.fields || {}).forEach(function (name) {
      var v = d.fields[name];
      form.querySelectorAll('[name="' + name + '"]').forEach(function (x) {
        if (x.type === 'radio' || x.type === 'checkbox') x.checked = Array.isArray(v) && v.indexOf(x.value) >= 0;
        else if (x.type !== 'file' && typeof v === 'string') x.value = v;
      });
    });
    if (d.customer) chooseCustomer(d.customer, (d.fields.serial || [])[0]);
  }
  form.addEventListener('submit', function () { try { localStorage.removeItem(DRAFT); } catch (e) {} });

  // Tạo nhanh khách: cửa sổ ngay trên màn, lưu xong tự chọn.
  function sheetError(msg) { var p = sheet.querySelector('[data-tpm-sheet-error]'); p.textContent = msg || ''; p.hidden = !msg; }
  $('[data-tpm-new]').addEventListener('click', function () {
    var text = q.value.trim(), digits = text.replace(/[^0-9]/g, '');
    sheet.querySelector('[data-tpm-new-name]').value = digits.length >= 8 && digits.length === text.replace(/\s/g, '').length ? '' : text;
    sheet.querySelector('[data-tpm-new-phone]').value = digits.length >= 8 ? digits : '';
    sheetError('');
    if (sheet.showModal) sheet.showModal(); else sheet.setAttribute('open', '');
  });
  sheet.querySelector('[data-tpm-sheet-close]').addEventListener('click', function () { sheet.close ? sheet.close() : sheet.removeAttribute('open'); });
  var saving = false;
  sheet.querySelector('[data-tpm-sheet-save]').addEventListener('click', function () {
    if (saving) return;
    var fd = new FormData();
    fd.append('csrf', form.querySelector('[name=csrf]').value);
    fd.append('form_key', sheet.dataset.tpmKey);
    fd.append('name', sheet.querySelector('[data-tpm-new-name]').value);
    fd.append('phone', sheet.querySelector('[data-tpm-new-phone]').value);
    saving = true;
    fetch('/tho/phieu-moi/khach', { method: 'POST', body: fd, credentials: 'same-origin' })
      .then(function (r) { return r.json().then(function (data) { return { ok: r.ok, data: data }; }); })
      .then(function (res) {
        saving = false;
        if (res.data.form_key) sheet.dataset.tpmKey = res.data.form_key;
        if (!res.ok) { sheetError(res.data.error || 'Không lưu được khách.'); return; }
        if (sheet.close) sheet.close(); else sheet.removeAttribute('open');
        chooseCustomer(res.data.customer);
        if (window.tdToast) window.tdToast('Đã tạo khách ' + res.data.customer.name);
      }).catch(function () { saving = false; sheetError('Mất kết nối, thử lại.'); });
  });

  restore();
  check();
})();
