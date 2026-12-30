'use strict';
// UI0: thành phần giao diện dùng chung. Chỉ là lớp tăng cường: không JS thì form vẫn gửi như thường,
// mọi kiểm tra quyền/tiền/kho vẫn ở máy chủ.
(function () {
  function buzz(ms) { try { if (navigator.vibrate) navigator.vibrate(ms || 20); } catch (e) { /* máy không hỗ trợ */ } }

  // ---- Thông báo nhỏ (toast) ----
  function stack() {
    var el = document.querySelector('[data-toast-stack]');
    if (!el) { el = document.createElement('div'); el.className = 'toast-stack'; el.dataset.toastStack = ''; document.body.appendChild(el); }
    return el;
  }
  window.tdToast = function (message, kind) {
    var t = document.createElement('div');
    t.className = 'toast' + (kind === 'bad' ? ' bad' : '');
    t.setAttribute('role', kind === 'bad' ? 'alert' : 'status');
    var text = document.createElement('span'); text.textContent = message; t.appendChild(text);
    if (kind === 'bad') {
      // Lỗi không tự ẩn để người dùng kịp đọc.
      var close = document.createElement('button'); close.type = 'button'; close.textContent = 'Đóng';
      close.addEventListener('click', function () { t.remove(); });
      t.appendChild(close);
    } else {
      setTimeout(function () { t.remove(); }, 3000);
      buzz(20);
    }
    stack().appendChild(t);
    return t;
  };
  document.querySelectorAll('[data-toast]').forEach(function (el) { window.tdToast(el.dataset.toast, el.dataset.toastKind); });
  document.addEventListener('click', function (event) {
    var b = event.target.closest('[data-toast-demo]');
    if (b) window.tdToast(b.dataset.toastDemo, b.dataset.toastKind);
  });

  // ---- Sáng / Tối, lưu trên từng máy ----
  function applyTheme(theme) {
    if (theme === 'dark' || theme === 'light') document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
  }
  document.querySelectorAll('[data-theme-toggle]').forEach(function (button) {
    button.addEventListener('click', function () {
      var current = document.documentElement.dataset.theme
        || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
      var next = current === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('td-theme', next); } catch (e) { /* trình duyệt chặn lưu */ }
    });
  });

  // ---- Vuốt từ trái sang phải để xác nhận ----
  // Markup: <div class="swipe" data-swipe data-tone="ok|danger|info"><button type="submit">Vuốt để …</button></div>
  // Chạm (không kéo) chỉ hiện hướng dẫn; bàn phím (Enter/Space) thì hỏi lại bằng confirm().
  // Lỗi TUẤN 27/10 "nhiều lúc không kéo được": chỉ nút tròn nhận kéo (đặt ngón vào chữ là không chạy),
  // nút bị khóa thì chạm vào chữ không báo gì, ô bắt buộc nằm trong mục đóng thì vuốt hết cũng không gửi mà không báo.
  // Nay kéo được từ bất kỳ chỗ nào trên thanh, khóa thì báo đúng mục còn thiếu. iOS 15: requestSubmit thay thế ở base.jinja.
  function bindSwipe(box) {
    var button = box.querySelector('button');
    if (!button || box.dataset.swipeBound) return;
    box.dataset.swipeBound = '1';
    box.classList.add('swipe-on');
    var knob = document.createElement('span');
    knob.className = 'swipe-knob'; knob.setAttribute('aria-hidden', 'true'); knob.textContent = '→';
    box.appendChild(knob);
    var drag = null, x = 0, quietClickUntil = 0, lockToast = null;
    function maxX() { return box.clientWidth - knob.offsetWidth - 12; }
    function setX(v) { x = v; knob.style.setProperty('--x', v + 'px'); }
    function locked() { return button.disabled || box.classList.contains('swipe-off'); }
    // iOS 15 không hiểu :has(): tự gắn lớp để nút tròn xám khi bị khóa.
    function syncLock() { box.classList.toggle('swipe-locked', locked()); }
    syncLock();
    if (window.MutationObserver) new MutationObserver(syncLock).observe(button, { attributes: true, attributeFilter: ['disabled'] });
    // TUẤN 10/12 "vuốt qua mà nút đứng yên không phản ứng gì": thanh bị khóa thì nút tròn không chạy và lý do chỉ hiện
    // ở thông báo trên đầu màn hình, xa ngón cái nên thợ không thấy. Nay lý do hiện ngay trên thanh vuốt vài giây,
    // nút tròn lắc nhẹ, kèm thông báo như cũ.
    var flashTimer = null, flashLabel = null;
    function flash(text) {
      if (flashLabel === null) flashLabel = button.textContent;
      button.textContent = text.length > 60 ? text.slice(0, 58) + '…' : text;
      box.classList.remove('swipe-why'); void box.offsetWidth; box.classList.add('swipe-why');
      buzz(60);
      clearTimeout(flashTimer);
      flashTimer = setTimeout(endFlash, 3000);
    }
    function endFlash() {
      clearTimeout(flashTimer);
      box.classList.remove('swipe-why');
      if (flashLabel !== null) button.textContent = flashLabel;
      flashLabel = null;
    }
    function hint(text) { flash(text); }
    function tell(text, kind) {
      flash(text);
      if (lockToast) lockToast.remove();  // chạm nhiều lần không chồng nhiều thông báo
      lockToast = window.tdToast(text, kind);
    }
    function explainLock() {
      // Thanh này đã gửi, không còn "Đang gửi…" mà nút vẫn bị khóa chống bấm lại: không bắt thợ tải lại trang.
      if (box.dataset.swipeSent && button.form && button.form.dataset.submitting) { unstick('Lần gửi trước chưa xong. Vuốt lại lần nữa.'); return; }
      if (button.dataset.photoBusy) { tell('Đang nén ảnh, chờ 1–2 giây rồi vuốt lại'); return; }
      // Ảnh màn thợ đang tải lên (technician-photos.js): trước đây báo "Còn thiếu: ảnh…" dù thợ vừa chụp xong.
      if (document.querySelector('.tech-photo[data-uploading]')) { tell('Ảnh đang tải lên, chờ vài giây rồi vuốt lại'); return; }
      var why = box.dataset.why || 'Chưa đủ điều kiện';
      var target = document.getElementById(button.getAttribute('aria-describedby') || '');
      if (target) {
        var missing = [].map.call(target.querySelectorAll('[data-check][data-ok="0"]'), function (li) { return li.dataset.label; });
        if (missing.length) why = 'Còn thiếu: ' + missing.join('; ');
        try { target.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (e) { target.scrollIntoView(); }
      }
      tell(why, 'bad');
    }
    function submit() {
      var form = button.form;
      if (!form) return;
      if (!button.formNoValidate && !form.noValidate && form.checkValidity && !form.checkValidity()) {
        // Ô bắt buộc nằm trong mục đang đóng thì trình duyệt không chỉ ra được: mở mục đó rồi báo.
        var bad = [].filter.call(form.elements, function (el) { return el.willValidate && !el.checkValidity(); })[0];
        for (var d = bad && bad.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) d.open = true;
        if (bad && bad.focus) { try { bad.focus(); } catch (e) { /* bỏ qua */ } }
        if (form.reportValidity) form.reportValidity();
        window.tdToast(bad && bad.validationMessage ? 'Chưa điền đủ: ' + bad.validationMessage : 'Chưa điền đủ thông tin bắt buộc', 'bad');
        return;
      }
      // Biết form có thật sự được gửi không: không có sự kiện submit (ô sai) hoặc bị chặn (confirm Hủy…) thì trả thanh về.
      var sent = false;
      function seen(e) { sent = e.target === form && (!e.defaultPrevented || form.hasAttribute('data-flush-draft')); }
      window.addEventListener('submit', seen, { once: true });
      form.requestSubmit(button);
      window.removeEventListener('submit', seen);
      return sent;
    }
    // Lỗi TUẤN 13/11 "vuốt vẫn chậm": vuốt hết thì nút tròn bật ngay về đầu thanh và không có gì báo đang gửi,
    // trong khi gửi qua mạng + mở trang mới mất 1–3 giây, nên thợ tưởng chưa ăn và vuốt lại.
    // Nay giữ nút tròn ở cuối, thanh đổi thành "Đang gửi…" (khóa vuốt lần hai) tới khi trang mới mở.
    var busyTimer = null, label = null;
    function busy(on) {
      clearTimeout(busyTimer);
      endFlash();
      box.classList.toggle('swipe-busy', on);
      if (on) {
        label = button.textContent; button.textContent = 'Đang gửi…';
        // TUẤN 16/11: gửi kèm ảnh qua 4G có khi quá 20 giây. Trước đây 20 giây là trả thanh về nhưng nút vẫn bị khóa
        // "chống bấm lại" (base.jinja) nên vuốt lại không được mà không báo gì. Nay 20 giây chỉ báo đang chờ;
        // 60 giây vẫn chưa có trả lời mới mở khóa hẳn cho vuốt lại (máy chủ chặn trùng bằng form_key + số phiên bản).
        busyTimer = setTimeout(function () {
          window.tdToast('Mạng chậm, vẫn đang gửi… đừng tắt màn hình');
          busyTimer = setTimeout(function () { unstick('Chưa gửi được. Kiểm tra mạng rồi vuốt lại.'); }, 40000);
        }, 20000);
      } else {
        if (label !== null) button.textContent = label;
        label = null; setX(0);
      }
    }
    // Mở khóa hẳn để vuốt lại: bỏ cả khóa chống bấm lại của base.jinja (máy chủ chặn trùng bằng form_key).
    function unstick(message) {
      busy(false);
      delete box.dataset.swipeSent;
      button.disabled = false;
      if (button.form) delete button.form.dataset.submitting;
      syncLock();
      window.tdToast(message, 'bad');
    }
    // Lỗi TUẤN 09/12 "nút vuốt đôi khi bị đứng": vuốt xong (Đang gửi…) rồi tắt màn hình/mở Zalo, quay lại trang thì
    // reset() trả thanh về đầu và hủy luôn hẹn giờ mở khóa 60 giây, nhưng nút vẫn bị khóa "chống bấm lại" (base.jinja):
    // thanh xám, chạm vào chỉ báo "Còn thiếu…", phải tải lại trang. Nay quay lại lúc đang gửi thì vẫn để "Đang gửi…"
    // (trang mới có thể sắp mở); 8 giây sau vẫn ở trang này nghĩa là lần gửi bị mất khi tắt màn hình: mở khóa cho vuốt lại.
    var BACK_WAIT = 8000;
    function backWhileBusy() {
      clearTimeout(busyTimer);
      busyTimer = setTimeout(function () { unstick('Chưa chắc đã gửi xong. Vuốt lại để gửi.'); }, BACK_WAIT);
    }
    function done() {
      buzz(40);
      if (box.dataset.swipeDemo !== undefined) { setX(0); window.tdToast(box.dataset.swipeDemo || 'Đã ghi nhận'); return; }
      setX(maxX());
      busy(true);
      var form = button.form, wasSubmitting = form && form.dataset.submitting;
      box.dataset.swipeSent = '1';
      if (!submit()) {
        delete box.dataset.swipeSent;
        busy(false);
        // Vuốt hết mà không gửi, cũng không có ô nào báo thiếu: nói rõ thay vì để nút tròn lặng lẽ bật về.
        if (wasSubmitting) { delete form.dataset.submitting; button.disabled = false; window.tdToast('Lần gửi trước chưa xong. Vuốt lại lần nữa.', 'bad'); }
      }
    }
    // Lỗi TUẤN 07/11 "sau khi tải ảnh thì không vuốt được, phải về Hôm nay vào lại": mở máy ảnh/chọn ảnh xong,
    // điện thoại có khi không gửi lại lúc nhấc ngón đã bấm nút Chụp ảnh, nên coi như vẫn còn một ngón đang chạm.
    // Ngón vuốt thật lúc đó không còn là "ngón chính" (isPrimary = false) và trước đây bị bỏ qua, thanh vuốt đứng im.
    // Nay nhận mọi ngón bấm vào thanh, chỉ theo đúng ngón đang kéo; quay lại trang (sau máy ảnh) thì xóa trạng thái kéo dở.
    // Lỗi TUẤN 23/11 "vẫn còn bàn tay ma, nhất là ngay sau khi tải ảnh": trên điện thoại thật, chạm vào nút Chụp ảnh
    // mở máy ảnh trước khi nhấc ngón, trình duyệt giữ lại một "ngón ma" chưa nhấc. Ngón vuốt thật thành ngón thứ hai:
    // trình duyệt coi hai ngón là thao tác phóng to/cuộn trang và hủy luồng sự kiện pointer (pointercancel), nút tròn
    // bật về đầu. Giả lập trên máy tính không có bộ nhận cử chỉ nên không thấy lỗi này.
    // Nay trên máy cảm ứng kéo bằng sự kiện chạm gốc (touchstart/touchmove/touchend) theo đúng mã ngón đang kéo:
    // chặn cuộn/phóng to ngay khi kéo ngang (preventDefault) và ngay khi có ngón ma, nên trình duyệt không cướp mất cử chỉ.
    // Chuột/bút vẫn dùng pointer. Quay lại trang (sau máy ảnh) thì xóa trạng thái kéo dở.
    var TOUCH = 'ontouchstart' in window;
    function reset() {
      if (drag && drag.capture != null) { try { box.releasePointerCapture(drag.capture); } catch (e) { /* đã nhả */ } }
      drag = null; box.classList.remove('swipe-drag');
      if (box.classList.contains('swipe-busy')) backWhileBusy(); else busy(false);
      syncLock();
    }
    function begin(id, clientX, clientY, capture) {
      if (box.classList.contains('swipe-busy')) { hint('Đang gửi, chờ chút…'); return false; }
      if (drag && drag.id !== id && drag.moved && Date.now() - drag.at < 1000) return false;  // ngón thứ hai trong lúc đang kéo thật
      if (locked()) { quietClickUntil = Date.now() + 800; explainLock(); return false; }
      drag = { id: id, start: clientX - x, x0: clientX, y0: clientY, moved: false, dir: '', at: Date.now(), capture: capture == null ? null : capture };
      box.classList.add('swipe-drag');
      return true;
    }
    function moveTo(clientX) {
      var v = Math.max(0, Math.min(maxX(), clientX - drag.start));
      if (v > 4) drag.moved = true;
      drag.at = Date.now();
      setX(v);
    }
    // TUẤN 10/12 "nút xanh nhưng vẫn không vuốt sang được": mọi lần vuốt không thành đều nói rõ vì sao ngay trên thanh
    // (trước đây buông giữa chừng, điện thoại ngắt thao tác hay kéo dọc thì nút tròn lặng lẽ bật về).
    function finish(ok, why) {
      var moved = drag.moved; drag = null;
      box.classList.remove('swipe-drag');
      quietClickUntil = Date.now() + 800;
      if (ok && moved && x >= maxX() * 0.8) { done(); return; }
      setX(0);
      if (why) hint(why);
      else if (!ok) hint('Điện thoại ngắt thao tác vuốt, vuốt lại');
      else if (!moved) hint('Đặt ngón vào nút tròn, vuốt hết sang phải');
      else hint('Vuốt hết sang phải mới xác nhận');
    }
    box.addEventListener('pointerdown', function (event) {
      if (event.button > 0 || (TOUCH && event.pointerType === 'touch')) return;
      if (!begin('p' + event.pointerId, event.clientX, event.clientY, event.pointerId)) return;
      try { box.setPointerCapture(event.pointerId); } catch (e) { drag.capture = null; }
    });
    document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') reset(); });
    window.addEventListener('pageshow', reset);
    window.addEventListener('focus', function () { if (!box.classList.contains('swipe-busy')) reset(); });
    box.addEventListener('pointermove', function (event) {
      if (!drag || drag.id !== 'p' + event.pointerId) return;
      moveTo(event.clientX);
      if (drag.moved && event.cancelable) event.preventDefault();
    });
    function release(event) {
      if (!drag || drag.id !== 'p' + event.pointerId) return;
      finish(event.type === 'pointerup');
    }
    box.addEventListener('pointerup', release);
    box.addEventListener('pointercancel', release);
    box.addEventListener('lostpointercapture', function (event) { if (drag && drag.id === 'p' + event.pointerId) finish(false); });
    function ours(event) {
      if (!drag) return null;
      for (var i = 0; i < event.changedTouches.length; i++) if (drag.id === 't' + event.changedTouches[i].identifier) return event.changedTouches[i];
      return null;
    }
    box.addEventListener('touchstart', function (event) {
      var t = event.changedTouches[0];
      if (!t) return;
      // Có ngón khác đang "chạm" (ngón ma sau máy ảnh): không cho trình duyệt hiểu thành phóng to/cuộn.
      if (event.touches.length > 1 && event.cancelable) event.preventDefault();
      begin('t' + t.identifier, t.clientX, t.clientY, null);
    }, { passive: false });
    document.addEventListener('touchmove', function (event) {
      var t = ours(event);
      if (!t) return;
      if (!drag.dir) {
        var dx = Math.abs(t.clientX - drag.x0), dy = Math.abs(t.clientY - drag.y0);
        // Chỉ nhường cho cuộn trang khi kéo hẳn lên/xuống; ngón cái hơi trượt lên rồi mới sang ngang vẫn tính là vuốt.
        if (dx < 8 && dy < 12) { if (event.cancelable && (event.touches.length > 1 || dx >= dy)) event.preventDefault(); return; }
        drag.dir = dy > dx * 2.5 && event.touches.length === 1 ? 'y' : 'x';
        if (drag.dir === 'y') { finish(false, 'Vuốt ngang sang phải, đừng kéo lên xuống'); return; }
      }
      if (event.cancelable) event.preventDefault();
      moveTo(t.clientX);
    }, { capture: true, passive: false });
    document.addEventListener('touchend', function (event) {
      if (ours(event)) { if (event.cancelable) event.preventDefault(); finish(true); }
    }, { capture: true, passive: false });
    document.addEventListener('touchcancel', function (event) { if (ours(event)) finish(false); }, true);
    // Lỗi TUẤN 17/12 (giao DB-26-00418, iPhone): "Ảnh sẵn sàng", nút tròn xanh mà vuốt không qua, thanh cũng không báo gì.
    // Thanh nằm trong khung cố định ở đáy màn hình; sau máy ảnh/bàn phím, Safari iPhone có lúc vẽ khung đúng chỗ nhưng
    // chạm vào lại rơi xuống phần trang phía sau (lỗi WebKit với khung cố định), nên thanh vuốt không nhận được ngón nào.
    // Nay nghe chạm ở cả trang: ngón đặt trong khung thanh vuốt mà trình duyệt giao cho phần tử khác thì thanh vẫn nhận.
    // Các sự kiện kéo/nhấc ngón cũng nghe ở cả trang (theo mã ngón), vì chúng đi theo phần tử đã nhận lúc chạm.
    document.addEventListener('touchstart', function (event) {
      var t = event.changedTouches[0];
      if (!t || box.contains(event.target) || (drag && drag.id === 't' + t.identifier)) return;
      if (!box.offsetParent) return;  // thanh đang ẩn (vd. trong mục đóng)
      // Lỗi TUẤN 30/12 (DV-26-00297, iPhone): ô "Mua gì / chi cho việc gì" trong khung Việc khác › Chi phí phát sinh
      // chạm vào không gõ được. Khung Việc khác phủ kín màn hình, che thanh vuốt; khi bàn phím đang mở (vừa gõ Số tiền),
      // Safari tính chỗ của thanh vuốt (khung cố định) lệch lên giữa màn hình, trùng ô Mua gì, nên đoạn trên chặn mất
      // cú chạm: ô không nhận con trỏ, bấm Lưu thì báo thiếu "Mua gì". Nay không giành chạm khi ngón đặt trong khung
      // phủ (Việc khác, hộp thoại) hoặc khi đang gõ phím: lúc đó thanh vuốt bị che/nằm dưới bàn phím, không vuốt được.
      if (event.target.closest && event.target.closest('.tho-other[open], dialog[open]')) return;
      var focused = document.activeElement;
      if (focused && (focused.isContentEditable || (focused.matches && focused.matches('textarea, input:not([type=radio]):not([type=checkbox]):not([type=file]):not([type=button]):not([type=submit]):not([type=hidden])')))) return;
      var r = box.getBoundingClientRect();
      if (t.clientX < r.left || t.clientX > r.right || t.clientY < r.top || t.clientY > r.bottom) return;
      if (event.cancelable) event.preventDefault();  // không để phần tử phía sau nhận bấm
      begin('t' + t.identifier, t.clientX, t.clientY, null);
    }, { capture: true, passive: false });
    button.addEventListener('click', function (event) {
      // detail === 0: bấm bằng bàn phím hoặc trình đọc màn hình.
      if (event.detail === 0 && Date.now() > quietClickUntil && window.confirm(button.textContent.trim() + '?')) {
        if (box.dataset.swipeDemo !== undefined) { event.preventDefault(); window.tdToast(box.dataset.swipeDemo || 'Đã ghi nhận'); }
        return;
      }
      event.preventDefault();
    });
  }
  document.querySelectorAll('[data-swipe]').forEach(bindSwipe);
  window.bindSwipe = bindSwipe;

  // ---- Chip điền nhanh lý do (data-fill) và nút mở khung (data-open-details) ----
  document.addEventListener('click', function (event) {
    var chip = event.target.closest('[data-fill-value]');
    if (chip) {
      var box = chip.closest('[data-fill]'), sel = box.dataset.fillSel || '[name="' + box.dataset.fill + '"]', scope = box, target = null;
      // Tìm ô cùng tên gần nhất đi ngược lên, để chip đặt ngoài form vẫn điền đúng ô.
      while (scope && !(target = scope.querySelector(sel))) scope = scope.parentElement;
      if (target) {
        target.value = chip.dataset.fillValue;
        target.dispatchEvent(new Event('input', { bubbles: true }));
        box.querySelectorAll('[data-fill-value]').forEach(function (b) { b.classList.toggle('on', b === chip); });
        buzz(15);
      }
      return;
    }
    var opener = event.target.closest('[data-open-details]');
    if (opener) {
      var details = document.querySelector(opener.getAttribute('href'));
      if (details && details.tagName === 'DETAILS') {
        event.preventDefault();
        details.open = true;
        details.scrollIntoView({ block: 'start', behavior: 'smooth' });
        var summary = details.querySelector('summary'); if (summary) summary.focus({ preventScroll: true });
      }
    }
  });

  // ---- Nút − / + cho ô số lượng ----
  document.addEventListener('click', function (event) {
    var b = event.target.closest('[data-step]');
    if (!b) return;
    var input = b.closest('.stepper').querySelector('input');
    // Số lẻ viết dấu phẩy (2,5) như ô nhập số lượng của server.
    function num(text) { return Number(String(text || '').replace(',', '.')); }
    var min = num(input.min) || 0, max = input.max ? num(input.max) : Infinity, cur = num(input.value) || 0;
    var v = Math.max(min, Math.min(max, Math.round((cur + Number(b.dataset.step)) * 1000) / 1000));
    if (Number(b.dataset.step) > 0 && v === cur) window.tdToast('Tối đa ' + input.max, 'bad');
    input.value = String(v).replace('.', ',');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });

  // ---- UX5a: bộ chọn hàng gọn. Chỉ hiện dòng gợi ý/đã chọn; mã khác tìm bằng ô tìm (không dấu). ----
  function fold(text) {
    return String(text || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd');
  }
  function pickerRows(root) {
    return Array.prototype.slice.call(root.querySelectorAll('[data-pick-row]'));
  }
  function renderPicker(root) {
    var box = root.querySelector('[data-pick-box]');
    if (!box) return;
    var search = box.querySelector('[data-pick-search]'), list = box.querySelector('[data-pick-results]');
    var hidden = pickerRows(root).filter(function (row) { return row.hidden; });
    box.hidden = hidden.length === 0;
    var count = box.querySelector('[data-pick-count]');
    if (count) count.textContent = hidden.length;
    var q = fold(search.value).trim(), all = box.dataset.showAll === '1';
    list.innerHTML = '';
    if (!q && !all) return;
    var words = q.split(/\s+/).filter(Boolean);
    hidden.filter(function (row) {
      var text = fold(row.dataset.pickText);
      return words.every(function (w) { return text.indexOf(w) >= 0; });
    }).slice(0, all && !q ? 200 : 12).forEach(function (row) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'pick-result'; b.dataset.pickTake = '';
      b.innerHTML = '<b></b><small></small>';
      b.querySelector('b').textContent = row.dataset.pickName || row.dataset.pickText;
      b.querySelector('small').textContent = row.dataset.pickMeta || '';
      b._row = row;
      list.appendChild(b);
    });
    if (!list.children.length) list.innerHTML = '<p class="hint">Không có mã nào khớp.</p>';
    else { list.firstElementChild.classList.add('pick-hl'); if (window.tdMarkHits) window.tdMarkHits(list, search.value); }
  }
  document.querySelectorAll('[data-item-picker]').forEach(function (root) {
    pickerRows(root).forEach(function (row) { if (row.hasAttribute('data-pick-extra')) row.hidden = true; });
    renderPicker(root);
    root.addEventListener('input', function (event) { if (event.target.closest('[data-pick-search]')) renderPicker(root); });
    root.addEventListener('keydown', function (event) {
      if (!event.target.closest('[data-pick-search]')) return;
      var all = Array.prototype.slice.call(root.querySelectorAll('[data-pick-take]'));
      var at = all.findIndex(function (b) { return b.classList.contains('pick-hl'); });
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (!all.length) return;
        event.preventDefault();
        at = Math.max(0, Math.min(all.length - 1, (at < 0 ? -1 : at) + (event.key === 'ArrowDown' ? 1 : -1)));
        all.forEach(function (b, i) { b.classList.toggle('pick-hl', i === at); });
        all[at].scrollIntoView({ block: 'nearest' });
        return;
      }
      if (event.key === 'Enter') {
        event.preventDefault();
        var chosen = all[at < 0 ? 0 : at];
        if (chosen) chosen.click();
      }
    });
    root.addEventListener('click', function (event) {
      var toggle = event.target.closest('[data-pick-all]');
      if (toggle) {
        var box = root.querySelector('[data-pick-box]');
        box.dataset.showAll = box.dataset.showAll === '1' ? '0' : '1';
        toggle.textContent = box.dataset.showAll === '1' ? 'Ẩn danh sách' : 'Xem tất cả';
        renderPicker(root); return;
      }
      var take = event.target.closest('[data-pick-take]');
      if (!take || !take._row) return;
      var row = take._row;
      row.hidden = false;
      root.querySelector('[data-pick-search]').value = '';
      row.dispatchEvent(new CustomEvent('item-picked', { bubbles: true }));
      renderPicker(root);
      var focus = row.querySelector('input:not([type=hidden]):not([type=checkbox])');
      if (focus) focus.focus();
    });
    root.addEventListener('item-picker-refresh', function () { renderPicker(root); });
  });

  // ---- Bộ lọc: đổi ô chọn là lọc ngay (dùng tìm trực tiếp nếu form có, không thì gửi form) ----
  document.addEventListener('change', function (event) {
    var el = event.target.closest && event.target.closest('[data-autosubmit]');
    // Thanh lọc chung (macro filter_bar): mọi ô chọn trong form data-autofilter cũng lọc ngay; ô tìm thì Enter.
    if (!el && event.target.form && event.target.form.hasAttribute('data-autofilter') && event.target.type !== 'search') el = event.target;
    // Tấm lọc trên điện thoại đang mở: chọn xong mới bấm "Xem kết quả", không gửi sau mỗi ô.
    if (el && el.form && el.form.classList.contains('lf-open')) return;
    if (!el || !el.form) return;
    var live = el.form.querySelector('[data-live]');
    if (live) live.dispatchEvent(new Event('input'));
    else if (el.form.requestSubmit) el.form.requestSubmit();
    else el.form.submit();
  });

  // ---- Đợt 2: khung danh sách. Nút "Bộ lọc (n)" mở/đóng tấm lọc; bấm cả dòng là mở chứng từ. ----
  document.addEventListener('click', function (event) {
    // Bấm nền mờ ngoài tấm lọc (chính form) cũng đóng tấm.
    var toggle = event.target.classList && event.target.classList.contains('lf-open') ? event.target : event.target.closest && event.target.closest('[data-lf-toggle]');
    if (toggle) {
      var bar = toggle.closest('.lf-bar'), open = !bar.classList.contains('lf-open');
      bar.classList.toggle('lf-open', open);
      bar.querySelectorAll('.lf-toggle').forEach(function (b) { b.setAttribute('aria-expanded', open ? 'true' : 'false'); });
      return;
    }
    var row = event.target.closest && event.target.closest('tr[data-href]');
    if (!row || event.target.closest('a, button, input, select, textarea, label, summary, form, details')) return;
    if (window.getSelection && String(window.getSelection())) return;
    if (event.ctrlKey || event.metaKey) window.open(row.dataset.href, '_blank');
    else location.href = row.dataset.href;
  });

  // ---- Phím tắt cho người ngồi máy tính ----
  function typing(el) {
    return el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
  }
  // ---- Ảnh: nén trên máy trước khi gửi (cạnh dài 1280px, JPEG) để tải nhanh, đỡ tốn dung lượng ----
  // Máy không nén được thì gửi ảnh gốc, server vẫn tự thu nhỏ. Ô chụp màn thợ (data-tech-camera) tự nén riêng.
  // Một đoạn nén chung cho cả màn thợ (technician-photos.js gọi window.tdShrinkPhoto).
  // Máy thiếu createImageBitmap (iOS cũ) vẫn nén qua <img>, để không gửi ảnh gốc vài MB (TUẤN 27/10: tải ảnh chậm).
  // Lỗi TUẤN 16/11 (giao DB-26-00163, iPhone): ảnh sau nén có mảng đen phía dưới và nén lâu. createImageBitmap(...,
  // { imageOrientation }) trên iOS trả kích thước lệch với hình vẽ ra. Nay giải mã bằng <img> (trình duyệt tự xoay theo EXIF,
  // vẽ đúng naturalWidth/Height), và nén quá 8 giây thì gửi ảnh gốc (máy chủ tự thu nhỏ) chứ không treo thanh vuốt.
  var PHOTO_SIDE = 1280, PHOTO_QUALITY = 0.72, PHOTO_TIMEOUT = 8000;
  function decodePhoto(file) {
    return new Promise(function (resolve, reject) {
      var img = new Image(), url = URL.createObjectURL(file);
      img.onload = function () { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = function () { URL.revokeObjectURL(url); reject(new Error('Không đọc được ảnh')); };
      img.src = url;
    });
  }
  function shrinkNow(file) {
    return decodePhoto(file).then(function (img) {
      var w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
      if (!w || !h) return file;
      var scale = Math.min(1, PHOTO_SIDE / Math.max(w, h)), canvas = document.createElement('canvas');
      canvas.width = Math.round(w * scale); canvas.height = Math.round(h * scale);
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      return new Promise(function (resolve) {
        canvas.toBlob(function (blob) {
          resolve(blob && blob.size < file.size ? new File([blob], file.name.replace(/\.[^.]*$/, '') + '.jpg', { type: 'image/jpeg' }) : file);
        }, 'image/jpeg', PHOTO_QUALITY);
      });
    });
  }
  function shrinkPhoto(file) {
    if (!/^image\//.test(file.type)) return Promise.resolve(file);
    return Promise.race([
      shrinkNow(file),
      new Promise(function (resolve) { setTimeout(function () { resolve(file); }, PHOTO_TIMEOUT); }),
    ]).catch(function () { return file; });
  }
  window.tdShrinkPhoto = shrinkPhoto;
  document.addEventListener('change', function (event) {
    var input = event.target;
    if (!input.matches || !input.matches('input[type=file]') || input.hasAttribute('data-tech-camera') || input.hasAttribute('data-photo-twin') || input.dataset.shrunk === '1' || !window.DataTransfer) return;
    var files = Array.prototype.slice.call(input.files || []);
    if (!files.some(function (f) { return /^image\//.test(f.type); })) return;
    event.stopImmediatePropagation();
    // form.elements có cả nút nằm ngoài form (form="…"), như thanh vuốt Giao xong ở đáy màn thợ: trước đây thanh vuốt
    // vẫn mở trong lúc nén, vuốt nhanh là gửi ảnh gốc vài MB qua 4G (TUẤN 13/11 "Giao xong chậm"). Chỉ mở lại nút do mình khóa.
    var buttons = input.form ? Array.prototype.filter.call(input.form.elements, function (b) { return b.tagName === 'BUTTON' && !b.disabled; }) : [];
    buttons.forEach(function (b) { b.disabled = true; b.dataset.photoBusy = '1'; });
    if (input.matches('[data-photo-pick]')) renderPicked(input, files, true);
    Promise.all(files.map(shrinkPhoto)).then(function (out) {
      try { var dt = new DataTransfer(); out.forEach(function (f) { dt.items.add(f); }); input.files = dt.files; } catch (e) { /* giữ ảnh gốc */ }
    }).then(function () {
      buttons.forEach(function (b) { b.disabled = false; delete b.dataset.photoBusy; });
      input.dataset.shrunk = '1';
      input.dispatchEvent(new Event('change', { bubbles: true }));
      delete input.dataset.shrunk;
    });
  }, true);

  // ---- Nút 🖼 Ảnh có sẵn (o_anh.jinja): chép ảnh đã chọn sang ô 📷 Chụp ảnh cạnh bên rồi xử lý như ảnh vừa chụp ----
  document.addEventListener('change', function (event) {
    var twin = event.target;
    if (!twin.matches || !twin.matches('[data-photo-twin]') || !twin.files.length) return;
    var btns = twin.closest('.photo-btns'), main = btns && btns.querySelector('input[type=file]:not([data-photo-twin])');
    if (!main) return;
    try {
      var dt = new DataTransfer();
      Array.prototype.slice.call(twin.files).forEach(function (f) { dt.items.add(f); });
      main.files = dt.files; twin.value = '';
    } catch (e) {
      // Trình duyệt không cho chép tệp: chuyển tên ô sang nút Ảnh có sẵn để form gửi đúng ảnh này.
      twin.name = main.name; twin.required = main.required; main.removeAttribute('name'); main.required = false; main.value = '';
      Array.prototype.slice.call(main.attributes).forEach(function (a) { if (/^data-(autosubmit|photo-pick)$/.test(a.name)) { twin.setAttribute(a.name, a.value); main.removeAttribute(a.name); } });
      twin.removeAttribute('data-photo-twin');
      twin.dispatchEvent(new Event('change', { bubbles: true }));
      return;
    }
    main.dispatchEvent(new Event('change', { bubbles: true }));
  });

  // ---- Ô ảnh chuẩn (o_anh.jinja pick): xem trước ảnh đã chụp, tối đa 2 ảnh; ảnh lưu cùng nút của form ----
  // TUẤN 16/11: "không biết ảnh đã lưu hay chưa, không có nút xóa ảnh". Ảnh hiện ngay khi chọn với dòng "Đang xử lý ảnh…",
  // xong thì "Ảnh sẵn sàng · lưu khi vuốt/bấm nút bên dưới"; mỗi ảnh có nút Xóa ảnh để chụp lại.
  function renderPicked(input, files, busy) {
    var box = input.closest('[data-photo-pick-box]'); if (!box) return;
    var list = box.querySelector('[data-photo-picked]'), note = box.querySelector('[data-photo-pick-note]');
    list.innerHTML = '';
    files.forEach(function (file, i) {
      var tile = document.createElement('article'); tile.className = 'tech-photo';
      var img = document.createElement('img'); img.alt = 'Ảnh đã chụp'; img.src = URL.createObjectURL(file);
      img.onload = function () { URL.revokeObjectURL(img.src); };
      var row = document.createElement('div'); row.className = 'photo-pick-row';
      var small = document.createElement('small'); small.dataset.photoState = busy ? 'busy' : 'ready';
      small.textContent = busy ? '⏳ Đang xử lý ảnh… chờ chút rồi vuốt' : '✓ Ảnh sẵn sàng · lưu khi vuốt/bấm nút bên dưới';
      var del = document.createElement('button'); del.type = 'button'; del.className = 'btn btn-ghost photo-del'; del.textContent = '✕ Xóa ảnh';
      del.disabled = !!busy; del.dataset.photoDel = String(i);
      row.appendChild(small); row.appendChild(del);
      tile.appendChild(img); tile.appendChild(row); list.appendChild(tile);
    });
    if (note) note.hidden = files.length > 0;
  }
  document.addEventListener('change', function (event) {
    var input = event.target;
    if (!input.matches || !input.matches('[data-photo-pick]')) return;
    var files = Array.prototype.slice.call(input.files || []);
    if (files.length > 2) {
      try { var dt = new DataTransfer(); files.slice(0, 2).forEach(function (f) { dt.items.add(f); }); input.files = dt.files; } catch (e) { /* trình duyệt cũ */ }
      files = files.slice(0, 2);
      if (window.tdToast) window.tdToast('Mỗi ô tối đa 2 ảnh, đã giữ 2 ảnh đầu', 'warn');
    }
    renderPicked(input, files, false);
  });
  document.addEventListener('click', function (event) {
    var del = event.target.closest && event.target.closest('[data-photo-del]');
    if (!del) return;
    var box = del.closest('[data-photo-pick-box]'), input = box && box.querySelector('input[data-photo-pick]');
    if (!input) return;
    var keep = Array.prototype.slice.call(input.files || []).filter(function (f, i) { return String(i) !== del.dataset.photoDel; });
    try { var dt = new DataTransfer(); keep.forEach(function (f) { dt.items.add(f); }); input.files = dt.files; }
    catch (e) { input.value = ''; keep = []; }
    renderPicked(input, keep, false);
    if (window.tdToast) window.tdToast(keep.length ? 'Đã xóa ảnh' : 'Đã xóa ảnh. Bấm Chụp ảnh để chụp lại');
  });
  // Nút chính bên ngoài trỏ vào ô ảnh (vd. "Tải ảnh sau sửa") khi chưa chọn ảnh: mở máy ảnh luôn.
  document.addEventListener('click', function (event) {
    var button = event.target.closest && event.target.closest('button[form]');
    var form = button && document.getElementById(button.getAttribute('form'));
    if (!form || !form.hasAttribute('data-photo-slot-form')) return;
    var input = form.querySelector('input[type=file]');
    if (input && !input.files.length) { event.preventDefault(); input.click(); }
  });
  document.addEventListener('invalid', function (event) {
    if (!event.target.matches || !event.target.matches('[data-photo-pick]')) return;
    if (window.tdToast) window.tdToast('Chụp ảnh trước khi lưu', 'bad');
    var box = event.target.closest('[data-photo-pick-box]'); if (box && box.scrollIntoView) box.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, true);

  document.addEventListener('keydown', function (event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === 'Escape') {
      var dialog = document.querySelector('dialog[open]');
      if (dialog) { dialog.close(); return; }
      var open = Array.prototype.slice.call(document.querySelectorAll('details[open]:not([data-web-menu]):not([data-nav-group])')).pop();
      if (open) { open.open = false; var s = open.querySelector('summary'); if (s) s.focus(); }
      return;
    }
    if (event.key === '/' && !typing(document.activeElement)) {
      var search = document.querySelector('main input[type=search], main input[data-live], main input[name=q]');
      if (search) { event.preventDefault(); search.focus(); }
    }
  });

  // Báo cáo sửa gọn (phương án A): dòng gập "Lỗi · việc đã làm" tóm tắt các nút đã chọn + Ghi thêm.
  function reportSummary(fold) {
    var out = fold.querySelector('[data-report-summary]'); if (!out) return;
    var picked = Array.prototype.map.call(fold.querySelectorAll('input[type=checkbox]:checked'), function (i) { return i.value; });
    var extra = fold.querySelector('[name=fix_extra]'); if (extra && extra.value.trim()) picked.push(extra.value.trim());
    out.textContent = picked.length ? picked.slice(0, 2).join(', ') + (picked.length > 2 ? ' +' + (picked.length - 2) : '') : out.dataset.empty;
  }
  function allSummaries() { document.querySelectorAll('[data-report-fold]').forEach(reportSummary); }
  document.addEventListener('change', function (event) { var fold = event.target.closest && event.target.closest('[data-report-fold]'); if (fold) reportSummary(fold); });
  document.addEventListener('input', function (event) { var fold = event.target.closest && event.target.closest('[data-report-fold]'); if (fold) reportSummary(fold); });
  window.addEventListener('load', allSummaries);  // sau khi nháp thợ được khôi phục
})();

// Lý do bấm một chạm (TUẤN duyệt 29/12/2026): nút trong [data-reason-chips] điền ô lý do của khung [data-reason-box]; "Khác…" để trống cho người dùng gõ.
document.addEventListener('click', function (event) {
  var chip = event.target.closest && event.target.closest('[data-reason-chips] [data-reason]');
  if (!chip) return;
  event.preventDefault();
  var box = chip.closest('[data-reason-box]'), area = box && box.querySelector('textarea');
  if (!area) return;
  area.value = chip.dataset.reason;
  area.dispatchEvent(new Event('input', { bubbles: true }));
  chip.parentNode.querySelectorAll('.chip').forEach(function (b) { b.classList.toggle('on', b === chip); });
  if (!chip.dataset.reason) area.focus();
});

// Nguồn khách một chạm trên đơn bán (TUẤN duyệt 29/12/2026): nút [data-lead-set] ghi vào ô ẩn lead_source của form đơn; bấm lại nút đang chọn để bỏ.
document.addEventListener('click', function (event) {
  var chip = event.target.closest && event.target.closest('[data-lead-set]');
  if (!chip) return;
  var box = document.querySelector('form[data-order-form] [data-lead-pick]'), input = box && box.querySelector('[name=lead_source]');
  if (!input) return;
  event.preventDefault();
  input.value = input.value === chip.dataset.leadSet ? '' : chip.dataset.leadSet;
  document.querySelectorAll('[data-lead-set]').forEach(function (b) { b.classList.toggle('on', b.dataset.leadSet === input.value); });
  if (window.tdLeadState) window.tdLeadState();
});
// Lưu thành khách hàng (đơn Khách lẻ): chọn khách có sẵn từ ô tìm.
document.addEventListener('click', function (event) {
  var b = event.target.closest && event.target.closest('[data-walk-in-assign] [data-order-pick]');
  if (!b) return;
  var box = b.closest('[data-walk-in-assign]');
  box.querySelector('input[name=customer_code]').value = b.dataset.orderPick;
  box.querySelector('[data-walk-in-name]').textContent = 'Chuyển sang: ' + b.dataset.orderPick + ' · ' + b.dataset.name;
  box.querySelector('.walk-in-options').replaceChildren();
});
