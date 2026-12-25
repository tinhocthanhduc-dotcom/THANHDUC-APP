// Chi phí phát sinh kế toán (25/12/2026): nút trả ghi số tiền theo khoản đang tick; tick chọn tất cả; đếm khoản duyệt nhiều.
(function () {
  const fmt = n => n.toLocaleString('vi-VN');
  document.querySelectorAll('[data-cp-pay]').forEach(form => {
    const boxes = [...form.querySelectorAll('input[name=expense_ids]')];
    const all = form.querySelector('[data-cp-all]');
    const sum = form.querySelector('[data-cp-sum]');
    const btn = form.querySelector('[data-cp-btn]');
    const update = () => {
      const on = boxes.filter(b => b.checked);
      sum.textContent = fmt(on.reduce((s, b) => s + Number(b.dataset.amount || 0), 0));
      btn.disabled = !on.length;
      if (all) { all.checked = on.length === boxes.length; all.indeterminate = on.length > 0 && on.length < boxes.length; }
    };
    boxes.forEach(b => b.addEventListener('change', update));
    if (all) all.addEventListener('change', () => { boxes.forEach(b => { b.checked = all.checked; }); update(); });
    update();
  });
  const bulk = document.querySelector('[data-cp-bulk]');
  if (bulk) {
    const picks = [...document.querySelectorAll('[data-cp-pick]')];
    const count = bulk.querySelector('[data-cp-n]');
    const update = () => { const n = picks.filter(p => p.checked).length; count.textContent = n; bulk.disabled = !n; };
    picks.forEach(p => p.addEventListener('change', update));
    update();
  }
})();
