// TUẤN 23/12/2026: thợ ghi hoặc xóa chi phí phát sinh mà trang không tải lại.
// Trước đây bấm "Lưu chi phí" là tải lại cả trang: báo cáo, tiền, vật tư vừa gõ (chưa kịp tự lưu nháp),
// ảnh đang tải lên dở và ảnh giao hàng đã chọn đều mất. Nay gửi ngầm rồi chỉ thay khung chi phí
// (các phần có data-inline-part) bằng bản mới từ máy chủ; phần còn lại của màn giữ nguyên.
(function () {
  function toast(message, kind) { if (window.tdToast) window.tdToast(message, kind); }

  function swap(doc) {
    document.querySelectorAll('[data-inline-part]').forEach(function (old) {
      var fresh = doc.getElementById(old.id);
      if (!fresh) { old.innerHTML = ''; return; }
      fresh = document.importNode(fresh, true);
      if (old.tagName === 'DETAILS') fresh.open = old.open;
      old.replaceWith(fresh);
      fresh.querySelectorAll('[data-money]').forEach(function (el) { if (window.bindMoney) window.bindMoney(el); });
    });
  }

  // Bắt ở pha capture để chạy trước khóa "chống bấm lại" của base.jinja (khóa đó bỏ qua sự kiện đã chặn).
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form.matches || !form.matches('form[data-inline-submit]') || !window.fetch || !window.DOMParser) return;
    e.preventDefault();
    if (form.dataset.inlineBusy) return;
    form.dataset.inlineBusy = '1';
    var buttons = [].filter.call(form.querySelectorAll('button'), function (b) { return b.type === 'submit'; });
    var labels = buttons.map(function (b) { return b.textContent; });
    buttons.forEach(function (b) { b.disabled = true; b.textContent = 'Đang lưu…'; });
    function release() {
      delete form.dataset.inlineBusy;
      buttons.forEach(function (b, i) { b.disabled = false; b.textContent = labels[i]; });
    }
    fetch(form.action, { method: 'POST', body: new FormData(form), credentials: 'same-origin' })
      .then(function (r) { return r.text().then(function (html) { return { ok: r.ok, html: html }; }); }, function () {
        throw new Error('Mất mạng, chưa lưu được chi phí. Bấm lại khi có mạng.');
      })
      .then(function (res) {
        var doc = new DOMParser().parseFromString(res.html, 'text/html');
        var err = doc.querySelector('main .alert.bad');
        var text = err ? err.textContent.trim() : '';
        if (!doc.querySelector('[data-inline-part]')) throw new Error(text || 'Chưa lưu được, thử lại.');
        swap(doc);  // lỗi nhập (thiếu số tiền…) cũng thay khung để form hiện lại số vừa nhập và mã gửi mới
        if (res.ok && !err) {
          toast(form.dataset.inlineOk || 'Đã lưu.', 'ok');
          // Màn phiếu: khung Việc khác phủ kín màn hình; lưu xong thì đóng để thợ thấy lại phiếu đang làm và khoản vừa ghi.
          var cover = form.dataset.inlineClose && document.querySelector(form.dataset.inlineClose);
          if (cover) {
            cover.open = false;
            var list = document.getElementById(form.dataset.inlineShow || '');
            if (list && list.firstElementChild) list.scrollIntoView({ block: 'center' });
          }
        } else toast(text || 'Chưa lưu được, thử lại.', 'bad');
      })
      .catch(function (error) { release(); toast(error.message, 'bad'); });
  }, true);
})();
