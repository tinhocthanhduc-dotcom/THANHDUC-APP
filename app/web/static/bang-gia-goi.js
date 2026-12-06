// Sửa gói sửa chữa (mẫu gọn TUẤN duyệt 15/11/2026): gõ giá là hiện ngay giá gồm VAT dưới ô.
(function () {
  var VAT = 8;
  function money(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }
  document.addEventListener('input', function (e) {
    var el = e.target.closest('[data-vat-src]');
    if (!el) return;
    var out = el.parentNode.querySelector('[data-vat]');
    if (!out) return;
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
