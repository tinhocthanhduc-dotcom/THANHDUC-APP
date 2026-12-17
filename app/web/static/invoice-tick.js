// Nhắc xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026): tích "Khách cần xuất hóa đơn" thì hiện thông tin xuất HĐ.
(() => {
  for (const box of document.querySelectorAll("[data-invoice-box]")) {
    const tick = box.querySelector("[data-invoice-tick]"),
      more = box.querySelector("[data-invoice-more]");
    if (!tick || !more) continue;
    const sync = () => {
      more.hidden = !tick.checked;
      box.classList.toggle("on", tick.checked);
    };
    tick.addEventListener("change", () => {
      sync();
      // Đơn bán: tích / bỏ tích lưu ngay (form riêng), không cần bấm nút.
      if (tick.hasAttribute("data-autosubmit") && tick.form) tick.form.requestSubmit();
    });
    // Nháp tự lưu khôi phục ô tích sau khi tải trang: đồng bộ lại khi trang hiện ra.
    addEventListener("pageshow", sync);
    setTimeout(sync, 400);
    sync();
  }
})();
