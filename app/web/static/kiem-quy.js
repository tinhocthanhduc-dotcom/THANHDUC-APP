// Kiểm quỹ (TUẤN duyệt mẫu 02/12/2026): tính chênh lệch ngay khi gõ số thực tế. Máy chủ vẫn tự tính lại khi lưu.
(function () {
  var form = document.querySelector('[data-kq-form]');
  if (!form) return;
  var book = parseInt(form.dataset.book || '0', 10) || 0;
  var director = !!form.dataset.director;
  var real = form.querySelector('[data-kq-real]');
  var box = form.querySelector('[data-kq-diff]');
  var label = form.querySelector('[data-kq-diff-label]');
  var value = form.querySelector('[data-kq-diff-value]');
  var will = form.querySelector('[data-kq-will]');
  var who = form.querySelector('[data-kq-who]');
  var go = form.querySelector('[data-kq-go]');
  var note = form.querySelector('[data-kq-note]');
  function fmt(n) { return n.toLocaleString('vi-VN'); }
  function update() {
    var raw = (real.value || '').replace(/\D/g, '');
    if (!raw) {
      box.className = 'kq-diff'; label.textContent = 'Nhập số thực tế để so với sổ'; value.textContent = ''; will.textContent = '';
      return;
    }
    var d = parseInt(raw, 10) - book;
    box.className = 'kq-diff ' + (d < 0 ? 'kq-thieu' : d > 0 ? 'kq-thua' : 'kq-khop');
    label.textContent = d < 0 ? 'Thiếu so với sổ' : d > 0 ? 'Thừa so với sổ' : 'Khớp với sổ';
    value.textContent = d ? fmt(Math.abs(d)) + ' đ' : '';
    note.required = d !== 0;
    if (d === 0) {
      will.textContent = 'Khớp: chỉ lưu lần kiểm, không lập phiếu.';
      who.textContent = 'Bước tiếp · ' + (director ? 'Giám đốc' : 'Kế toán');
      go.textContent = 'Lưu lần kiểm';
    } else {
      will.textContent = 'Sẽ lập ' + (d < 0 ? 'phiếu chi ' : 'phiếu thu ') + fmt(Math.abs(d)) + ' đ, danh mục Chênh lệch kiểm quỹ (' +
        (d < 0 ? 'thiếu' : 'thừa') + '), ghi ngày hôm nay.' + (director ? '' : ' Giám đốc duyệt rồi mới ghi sổ.');
      who.textContent = 'Bước tiếp · ' + (director ? 'Giám đốc' : 'Kế toán gửi, giám đốc duyệt');
      go.textContent = director ? 'Ghi sổ chênh lệch' : 'Gửi giám đốc duyệt';
    }
  }
  real.addEventListener('input', update);
  update();
})();
