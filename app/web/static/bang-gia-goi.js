// Sửa gói sửa chữa (mẫu gọn TUẤN duyệt 15/11/2026): gõ giá là hiện ngay giá gồm VAT dưới ô.
(function () {
  function money(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }
  document.addEventListener('input', function (e) {
    var el = e.target.closest('[data-vat-src]');
    if (!el) return;
    var out = el.parentNode.querySelector('[data-vat]');
    if (!out) return;
    // Thuế VAT mặc định (Thiết lập tài chính), máy chủ ghi vào khung trang.
    var VAT = Number(el.closest('[data-vat-rate]').dataset.vatRate);
    var p = parseInt(String(el.value).replace(/\D/g, ''), 10) || 0;
    out.textContent = p ? 'gồm VAT ' + money(Math.floor((p * (100 + VAT) + 50) / 100)) : '';
  });
})();

// Gói theo nhóm máy (TUẤN 06/12/2026): Thêm gói → chọn gói có sẵn hoặc gõ gói mới; đổi tên gói còn ở nhóm khác → hỏi chỉ nhóm này hay mọi nhóm.
(function () {
  var form = document.getElementById('bgn-form');
  if (!form) return;
  var pick = form.querySelector('[data-bgn-pick]'), fresh = form.querySelector('[data-bgn-new]');
  function src() {
    var on = form.querySelector('[data-bgn-src]:checked');
    var isNew = !on || on.value === 'moi';
    if (pick) { pick.hidden = isNew; pick.querySelector('select').disabled = isNew; }
    if (fresh) { fresh.hidden = !isNew; fresh.querySelector('input').disabled = !isNew; }
  }
  form.addEventListener('change', function (e) { if (e.target.matches('[data-bgn-src]')) src(); });
  if (pick || fresh) src();
  var name = form.querySelector('[data-bgn-name]'), box = form.querySelector('[data-bgn-rename]');
  if (name && box) name.addEventListener('input', function () { box.hidden = name.value.trim() === name.dataset.old; });
})();

// 2 loại giá (TUẤN duyệt 23/12/2026): gõ giá tại cửa hàng thì ô tận nơi tự điền +50% / +40% / +30% theo mức giá,
// làm tròn 10.000. Ô tận nơi người dùng đã tự gõ thì không ghi đè.
(function () {
  function money(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }
  function num(v) { return parseInt(String(v || '').replace(/\D/g, ''), 10) || 0; }
  function pct(base) { return base < 300000 ? 50 : base <= 1000000 ? 40 : 30; }
  function tanNoi(p, base) { return Math.floor((p * (100 + pct(base || p)) + 500000) / 1000000) * 10000; }
  document.addEventListener('input', function (e) {
    var dst = e.target.closest('[data-tn-dst]');
    if (dst) { dst.dataset.tnTyped = dst.value.trim() ? '1' : ''; return; }
    var src = e.target.closest('[data-tn-src]');
    if (!src) return;
    var target = document.querySelector('[data-tn-dst="' + src.dataset.tnSrc + '"]');
    if (!target || target.dataset.tnTyped === '1') return;
    var p = num(src.value), base = p;
    if (src.dataset.tnBase) base = num((document.querySelector('[data-tn-src="' + src.dataset.tnBase + '"]') || {}).value) || p;
    target.value = p ? money(tanNoi(p, base)) : '';
    target.dispatchEvent(new Event('input', { bubbles: true }));
    target.dataset.tnTyped = '';
  });
  document.querySelectorAll('[data-tn-dst]').forEach(function (el) { el.dataset.tnTyped = el.value.trim() ? '1' : ''; });
})();
