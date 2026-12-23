// Khung "Giao tới" của đơn bán (TUẤN duyệt mẫu 23/12/2026): chọn địa chỉ chính / địa điểm đã lưu / + Địa chỉ khác
// thì điền sẵn Địa chỉ giao, Người nhận, SĐT người nhận; vẫn sửa tay được. Đổi khách trên màn tạo đơn thì tải lại khung.
(function () {
  function set(form, name, value) {
    var el = form.querySelector('[name=' + name + ']');
    if (!el || el.value === value) return;
    el.value = value;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  }
  function pick(radio) {
    var form = radio.form, box = radio.closest('[data-ship-to]');
    var save = box && box.querySelector('[data-ship-save]');
    if (save) save.hidden = radio.value !== 'NEW';
    if (radio.value === 'NEW') {
      set(form, 'delivery_address', '');
      var addr = form.querySelector('[name=delivery_address]'); if (addr) addr.focus();
      return;
    }
    set(form, 'delivery_address', radio.dataset.address || '');
    if (radio.dataset.contact) set(form, 'contact_name', radio.dataset.contact);
    if (radio.dataset.phone) set(form, 'recipient_phone', radio.dataset.phone);
  }
  document.addEventListener('change', function (e) {
    if (e.target.matches('[data-ship-to] [name=delivery_site_id]')) pick(e.target);
  });
  // Màn tạo đơn: chọn khách khác thì lấy khung Giao tới của khách đó.
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-kind=customer]');
    if (!b) return;
    var form = b.closest('form'), box = form && form.querySelector('[data-ship-to]');
    var code = b.dataset.orderPick || '';
    if (!form || !code) return;
    setTimeout(function () {
      var input = form.querySelector('[name=customer_code]');
      code = (input && input.value) || code;
      fetch('/don-ban/giao-toi?customer_code=' + encodeURIComponent(code), {credentials: 'same-origin'})
        .then(function (r) { return r.ok ? r.text() : ''; })
        .then(function (html) {
          var slot = form.querySelector('[data-ship-to]') || form.querySelector('[data-ship-slot]');
          if (!slot || !html.trim()) return;
          var tmp = document.createElement('div'); tmp.innerHTML = html.trim();
          var fresh = tmp.querySelector('[data-ship-to]'); if (!fresh) return;
          slot.replaceWith(fresh);
          var main = fresh.querySelector('[name=delivery_site_id][value=""]');
          var addr = form.querySelector('[name=delivery_address]');
          if (main && addr && !addr.value.trim()) pick(main);
        }).catch(function () {});
    }, 0);
  });
})();
