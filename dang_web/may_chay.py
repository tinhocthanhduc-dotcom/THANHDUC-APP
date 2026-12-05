"""Máy đăng web chạy nền (lệnh `cho-viec`, container dang-web-may).

Nhận việc từ màn Đăng web trong app qua thư mục chung (xem hang_doi.py):
soạn (kiểm trùng → AI viết → xử lý ảnh) rồi chờ anh xem trước. Database app chỉ đọc.
Sản phẩm: anh bấm "Duyệt và đăng" thì lên web công khai, "Chỉ lưu nháp" thì lên Bản nháp. Máy không tự đăng việc thường:
chỉ việc người đã bấm (app ghi cong_khai + duyet_boi) mới lên công khai. Bài viết luôn là Bản nháp.
Ngoại lệ duy nhất (TUẤN chọn phương án A 25/11/2026): sản phẩm từ ảnh do app Dịch vụ SEO gửi (tu_dang), không giá,
không số tháng bảo hành, đã nhắn Zalo cho anh trước 4 giờ mà anh không bấm Hoãn (hang_doi.den_han_tu_dang).
"""
from __future__ import annotations

import re
import time
import traceback
from dataclasses import replace
from pathlib import Path

from . import anh as anh_mod
from . import giu_anh
from . import anh_mxh
from . import dang
from . import hang_doi as hd
from . import ve_anh
from .cau_hinh import CauHinh
from .viet_bai import ChoTraLoi, chu_tu_html
from .so_ten import _ten
from .tren_web import CayDanhMuc, gon_danh_muc
from .wordpress import (LoiWeb, WordPress, anh_trong_bai, bai_co_the_trung, chen_sau_h2, link_sua, slug, sp_co_the_trung,
                        thay_anh_trong_bai, tieu_de_h2, tim_danh_muc, xoa_anh_trong_bai,
                        doi_alt_trong_bai, h2_truoc)



SO_ANH_TRONG_BAI = 3  # tối đa số ảnh chèn vào thân mô tả / thân bài
MOI_NHAP_NGAY = 30  # hàng nhập trong chừng này ngày là "mới nhập" (giống màn Đăng web)
SO_ANH_BAI_VIET = 4  # bài viết: ảnh đầu làm ảnh đại diện, tối đa 3 ảnh sau chèn vào thân bài
# Dặn thêm AI khi soạn sản phẩm tự đăng (không người duyệt từng chữ): TUẤN chọn phương án A 25/11/2026.
DAN_TU_DANG = (
    "CHẾ ĐỘ TỰ ĐĂNG, không có người duyệt từng chữ:\n"
    "- Không ghi giá, không ghi số tháng bảo hành. Nhắc bảo hành thì chỉ ghi: Bảo hành tại Thành Đức, liên hệ để biết thời hạn.\n"
    "- Thông số kỹ thuật, máy tương thích, số trang in: chỉ ghi điều tìm thấy trên trang của hãng sản xuất và khớp đúng model. "
    "Điểm nào không chắc thì BỎ HẲN khỏi bài, không viết chung chung, không đưa vào can_kiem_tra.\n"
    "- can_kiem_tra để trống. Chỉ ghi vào đó khi không xác định được đúng sản phẩm (ảnh và tên không khớp, không rõ model).\n"
    "- Mời khách bấm Yêu cầu báo giá hoặc gọi hotline để biết giá."
)


def in_(s: str = "") -> None:
    print(f"[{hd.bay_gio():%H:%M:%S}] {s}", flush=True)


def ten_ai(ch: CauHinh) -> str:
    """Tên loại AI 'tự động' đang dùng, để màn app ghi rõ (trống nếu chưa có khóa)."""
    ncc = ch.ai_nha_cung_cap
    if ncc == "mau":
        return ""
    if not ncc:
        ncc = "claude" if ch.anthropic_api_key else ("openai" if ch.openai_api_key else "")
    if ncc == "openai" and ch.openai_api_key:
        return f"ChatGPT ({ch.openai_model})"
    if ncc == "claude" and ch.anthropic_api_key:
        return f"Claude ({ch.ai_model})"
    return ""


class MayDangWeb:
    def __init__(self, ch: CauHinh, wp: WordPress | None = None, nguoi_viet=None, ket_noi_db=None, hang_moi=None):
        self.ch = ch
        self.goc = ch.thu_muc
        self._wp = wp
        self._nguoi_viet = nguoi_viet  # dùng trong kiểm thử; thật thì chọn theo cách viết của từng việc
        self._ket_noi_db = ket_noi_db
        self._hang_moi = hang_moi  # dùng trong kiểm thử: hàm trả [(mã, tên)] hàng mới nhập
        self._danh_muc: list[dict] | None = None

    # ---------- phụ ----------
    @property
    def co_wp(self) -> bool:
        return self._wp is not None or bool(self.ch.wp_user and self.ch.wp_app_password)

    def wp(self) -> WordPress:
        if self._wp is None:
            if not (self.ch.wp_user and self.ch.wp_app_password):
                raise RuntimeError("Chưa đặt WP_USER và WP_APP_PASSWORD trong deploy/.env trên Z2.")
            self._wp = WordPress(self.ch.wp_url, self.ch.wp_user, self.ch.wp_app_password)
        return self._wp

    def danh_muc(self) -> list[dict]:
        if self._danh_muc is None:
            self._danh_muc = self.wp().danh_muc_sp()
            hd.ghi_json(hd.file_danh_muc(self.goc), sorted({d.get("name", "") for d in self._danh_muc if d.get("name")}))
        return self._danh_muc

    def lay_san_pham(self, code: str):
        if self._ket_noi_db:
            return self._ket_noi_db(code)
        from .du_lieu import ket_noi, lay_san_pham

        with ket_noi(self.ch.database_url) as conn:
            return lay_san_pham(conn, [code]).get(code)

    def nguoi_viet(self, v: dict):
        if self._nguoi_viet is not None:
            return self._nguoi_viet
        from .viet_bai import NguoiVietChatGPTWeb, NguoiVietMau, chon_nguoi_viet

        cach = v.get("cach_viet")
        if cach == "mau":
            return NguoiVietMau()
        if cach in ("chatgpt_web", "codex"):
            # Codex trên máy chủ trả lời qua cửa /ai/dang-web thay cho bước anh dán tay.
            return NguoiVietChatGPTWeb(hd.thu_muc_mot_viec(self.goc, v["id"]))
        if not ten_ai(self.ch):
            raise RuntimeError("Chưa có khóa AI (OPENAI_API_KEY hoặc ANTHROPIC_API_KEY). Chọn cách viết ChatGPT web hoặc Mẫu có sẵn.")
        return chon_nguoi_viet(self.ch)

    def _cap_nhat(self, v: dict, trang_thai: str, **them) -> None:
        def ham(x):
            x.update(them)
            x["trang_thai"] = trang_thai

        hd.sua(self.goc, v["id"], ham)

    def _anh_goc(self, v: dict) -> list[Path]:
        d = hd.thu_muc_mot_viec(self.goc, v["id"])
        files = [d / f for f in v.get("anh_goc", []) if (d / f).exists()]
        if not files and v["loai"] == "san_pham":
            files = anh_mod.tim_anh(self.ch.anh_goc, v["ma"])
        return files

    # ---------- soạn ----------
    def soan(self, v: dict) -> None:
        if v["loai"] == "mang_xa_hoi":
            self._soan_mxh(v)
        elif v.get("kieu") == "sua_anh":
            self._soan_sua_anh(v)
        elif v.get("kieu") == "sua_web":
            self._soan_sua_web(v)
        elif v.get("kieu") == "xep_danh_muc":
            self._soan_xep(v)
        elif v["loai"] == "san_pham":
            self._soan_san_pham(v)
        else:
            self._soan_bai(v)

    def _kiem_trung(self, v: dict, ham, ten: str) -> bool:
        """True nếu đã chuyển việc sang Có thể trùng."""
        if v.get("van_dang") or v.get("wp_id") or not self.co_wp:
            return False
        giong = ham(self.wp(), ten)
        if not giong:
            return False
        for g in giong:
            if g.get("id"):
                g["link_sua"] = link_sua(self.ch.wp_url, g["id"])
        self._cap_nhat(v, hd.CO_THE_TRUNG, trung=giong[:5], trung_sku=False)
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua(
            "Sản phẩm" if v["loai"] == "san_pham" else "Bài viết", v.get("ma") or v.get("chu_de", ""), "CÓ THỂ TRÙNG",
            [f"{g['ten']} ({g['trang_thai']}) {g['link']}" for g in giong]))
        return True

    def _goi_ai(self, v: dict, nv, goi):
        """Gọi AI; với ChatGPT web thì dừng chờ anh dán, câu trả lời sai dạng thì xin dán lại."""
        try:
            return goi()
        except ChoTraLoi as e:
            self._cap_nhat(v, hd.CHO_DAN, lenh_chatgpt=e.file_lenh.read_text(encoding="utf-8"),
                           file_tra_loi=e.file_tra_loi.name)
            return None
        except Exception as e:
            ten = v.get("file_tra_loi")
            if v.get("cach_viet") in ("chatgpt_web", "codex") and ten:
                p = hd.thu_muc_mot_viec(self.goc, v["id"]) / ten
                if p.exists():
                    p.unlink()
                    self._cap_nhat(v, hd.CHO_DAN, loi=f"Câu trả lời chưa đúng dạng ({e}). Dán lại đúng khối JSON ChatGPT trả về.")
                    return None
            raise

    def _soan_san_pham(self, v: dict) -> None:
        sp = self.lay_san_pham(v["ma"])
        if not sp:
            raise RuntimeError(f"Không thấy mã {v['ma']} trong Hàng hóa (hoặc đã ngừng dùng).")
        tu_dang = bool(v.get("tu_dang"))
        if tu_dang:  # AI không thấy giá, bảo hành nên không viết ra
            sp = replace(sp, sale_price=0, warranty_months=0)
        if self.co_wp and not v.get("wp_id") and not v.get("van_dang"):
            co_san = self.wp().tim_sp_theo_sku(sp.code)
            if co_san:
                g = {"id": co_san["id"], "ten": co_san.get("name", ""), "link": co_san.get("permalink", ""),
                     "trang_thai": co_san.get("status", ""), "link_sua": link_sua(self.ch.wp_url, co_san["id"])}
                self._cap_nhat(v, hd.CO_THE_TRUNG, trung=[g], trung_sku=True)
                return
        if self._kiem_trung(v, sp_co_the_trung, sp.name):
            return
        files = self._anh_goc(v)  # không có ảnh vẫn soạn được: lên web dạng chữ, bổ sung ảnh sau bằng Sửa bằng AI
        nv = self.nguoi_viet(v)
        ghi_chu = v.get("ghi_chu") or dang.doc_ghi_chu(self.ch, sp.code)
        if tu_dang:
            ghi_chu = f"{ghi_chu}\n\n{DAN_TU_DANG}".strip()
        kq = self._goi_ai(v, nv, lambda: nv.viet_san_pham(sp, ghi_chu, len(files), self.ch.hotline))
        if kq is None:
            return
        d = kq.du_lieu
        ten_anh = slug(d.get("slug") or d["ten_web"], 60) or sp.code.lower()
        anh_ds = dang.xu_ly_anh(self.ch, ten_anh, files, self.ch.tach_nen and v.get("tach_nen", True), logo=not v.get("da_co_logo"))
        dm = None
        try:
            dm = tim_danh_muc(sp.group_name, self.danh_muc(), dang.doc_bang_nhom(self.ch)) if self.co_wp else None
        except LoiWeb:
            pass
        self._cap_nhat(
            v, hd.XEM_TRUOC,
            ten=sp.name, noi_dung=d, anh_web=[a for a, _ in anh_ds], anh_nguon=[str(f) for f in files],
            chi_phi=kq.mo_ta_chi_phi, model=getattr(nv, "model", ""), ghi_chu_ai=kq.ghi_chu,
            can_kiem_tra=d.get("can_kiem_tra", []), gia="" if tu_dang else dang.gia_web(sp, self.ch),
            danh_muc=(dm or {}).get("name") or sp.group_name, loi="",
            **({"ly_do_khong_tu_dang": ly_do_khong_tu_dang(d, files) or self._ly_do_danh_muc(sp, dm)} if tu_dang else {}),
        )

    def _ly_do_danh_muc(self, sp, dm: dict | None) -> str:
        """Tự đăng: không ghép được danh mục web thì Woo gán danh mục mặc định (sai chỗ) → chờ anh chọn (TUẤN 03/12)."""
        if dm or not self.co_wp:
            return ""
        return (f"Chưa ghép được nhóm hàng \"{sp.group_name or '(trống)'}\" với danh mục nào trên web: "
                "anh chọn danh mục ở đây, hoặc thêm vào bảng nhóm → danh mục.")

    def _ung_vien_bai(self, v: dict) -> list[dict]:
        """Ngoài tìm trên web: mọi bài đã lấy về khi bấm Cập nhật từ web + bài tạo trước đang nằm trong hàng (TUẤN 05/11)."""
        ra = [{"id": b.get("id"), "title": b.get("ten", ""), "status": b.get("trang_thai", ""), "link": b.get("xem", "")}
              for b in (hd.doc_json(hd.file_bai_web(self.goc), {}) or {}).get("ds") or [] if b.get("id")]
        for x in hd.ds(self.goc):
            if x.get("id") == v.get("id") or x.get("loai") != "bai_viet" or x.get("kieu") or x.get("trang_thai") in (hd.BO, hd.LOI):
                continue
            if x.get("trang_thai") in (hd.CHO_SOAN, hd.DANG_SOAN, hd.CO_THE_TRUNG) and x.get("tao_luc", "") >= v.get("tao_luc", ""):
                continue  # hai bài cùng chưa viết: chỉ bài tạo trước chặn bài tạo sau
            ra.append({"id": x.get("wp_id"), "title": x.get("ten") or x.get("chu_de") or "",
                       "status": "hang_cho" if x.get("trang_thai") != hd.DA_DANG else "draft", "link": ""})
        return ra

    def _trung_sau_khi_viet(self, v: dict, d: dict) -> list[dict]:
        """AI đã đặt tiêu đề: so lại với web, chỉ cảnh báo ở màn xem trước (không bắt viết lại, đỡ tốn AI)."""
        if v.get("van_dang") or v.get("wp_id") or not self.co_wp:
            return []
        try:
            giong = bai_co_the_trung(self.wp(), d.get("tieu_de") or "", self._ung_vien_bai(v))
        except Exception as exc:  # noqa: BLE001 — kiểm tra phụ, lỗi mạng không làm hỏng bài đã viết
            in_(f"  Không kiểm tra lại trùng được: {exc}")
            return []
        for g in giong:
            if g.get("id") and g.get("trang_thai") != "hang_cho":
                g["link_sua"] = link_sua(self.ch.wp_url, g["id"])
        return giong[:5]

    def _soan_bai(self, v: dict) -> None:
        cd = v["chu_de"]
        if self._kiem_trung(v, lambda wp, ten: bai_co_the_trung(wp, ten, self._ung_vien_bai(v)), cd):
            return
        nv = self.nguoi_viet(v)
        kq = self._goi_ai(v, nv, lambda: nv.viet_bai(cd, v.get("ghi_chu") or dang.doc_ghi_chu(self.ch, slug(cd, 60)), self.ch.hotline))
        if kq is None:
            return
        d = kq.du_lieu
        files = self._anh_goc(v)[:SO_ANH_BAI_VIET]
        anh_ds = dang.xu_ly_anh(self.ch, slug(d.get("slug") or d["tieu_de"], 60), files, False,
                                logo=not v.get("da_co_logo")) if files else []
        self._cap_nhat(
            v, hd.XEM_TRUOC,
            ten=d["tieu_de"], noi_dung=d, anh_web=[a for a, _ in anh_ds], anh_nguon=[str(f) for f in files],
            chi_phi=kq.mo_ta_chi_phi, model=getattr(nv, "model", ""), ghi_chu_ai=kq.ghi_chu,
            can_kiem_tra=d.get("can_kiem_tra", []), loi="", trung_sau=self._trung_sau_khi_viet(v, d),
        )
        if v.get("ve_anh") and not files:
            self._gui_ve_anh(v, d)

    def _gui_ve_anh(self, v: dict, d: dict) -> None:
        """Bài đã viết xong: gửi Codex vẽ 3 ảnh theo tiêu đề + dàn ý H1/H2 (TUẤN 02/11). Đang vẽ thì thôi."""
        try:
            cu = ve_anh.moi_nhat(self.goc, viec_id=v["id"])
            if cu and cu.get("trang_thai") in ve_anh.DANG_CHAY:
                return
            ve_anh.tao(self.goc, chu_de=d.get("tieu_de") or v.get("chu_de", ""), viec_id=v["id"], tom_tat=d.get("tom_tat", ""),
                       dan_y=ve_anh.dan_y_bai(d.get("noi_dung_html", "")))
        except Exception as exc:  # noqa: BLE001 — vẽ ảnh lỗi không làm hỏng bài đã viết; anh bấm Vẽ ở màn xem trước
            in_(f"  Không gửi được yêu cầu vẽ ảnh: {exc}")

    # ---------- đăng ----------
    def _anh_len_web(self, v: dict, alt: str, tach_nen: bool) -> list[dict]:
        ds = [(t, (self.ch.anh_da_xu_ly / t).read_bytes()) for t in v.get("anh_web", []) if (self.ch.anh_da_xu_ly / t).exists()]
        nguon = [Path(p) for p in v.get("anh_nguon", [])]
        return dang.tai_anh_len_day_du(self.wp(), self.ch, ds, alt, nguon, tach_nen, logo=not v.get("da_co_logo")) if ds else []

    def dang(self, v: dict) -> None:
        if v["loai"] == "mang_xa_hoi":
            raise RuntimeError("Bài mạng xã hội anh đăng tay, máy không đăng.")
        if v.get("kieu") == "sua_anh":
            return self._dang_sua_anh(v)
        if v.get("kieu") == "sua_web":
            return self._dang_sua_web(v)
        if v.get("kieu") == "xep_danh_muc":
            return self._dang_xep(v)
        if v.get("kieu") == "ghi_sku":
            return self._dang_ghi_sku(v)
        if v.get("go"):
            return self._go_ve_nhap(v)
        wp = self.wp()
        d = v["noi_dung"]
        if v["loai"] == "san_pham":
            sp = self.lay_san_pham(v["ma"])
            if not sp:
                raise RuntimeError(f"Không thấy mã {v['ma']} trong Hàng hóa (hoặc đã ngừng dùng).")
            anh = self._anh_len_web(v, d.get("alt_anh") or d["ten_web"], self.ch.tach_nen and v.get("tach_nen", True))
            ids = [m["id"] for m in anh]
            dm = tim_danh_muc(v.get("danh_muc") or sp.group_name, self.danh_muc(), dang.doc_bang_nhom(self.ch))
            payload = dang.payload_san_pham(sp, d, self.ch, ids, dm)
            payload["description"] = dang.chen_anh(payload["description"], anh[1:1 + SO_ANH_TRONG_BAI])  # TUẤN 02/11: không chèn ảnh đại diện
            gia = "" if v.get("tu_dang") else re.sub(r"\D", "", str(v.get("gia") or ""))
            if gia and int(gia) > 0:
                payload["regular_price"] = gia
            else:
                payload.pop("regular_price", None)
            if not ids:
                payload.pop("images", None)
            # TUẤN 08/11 (Đợt 4): chỉ đăng công khai khi người đã bấm "Duyệt và đăng" (app ghi cong_khai + duyet_boi).
            cong_khai = bool(v.get("cong_khai") and v.get("duyet_boi"))
            moi = wp.sua_sp(v["wp_id"], payload, cong_khai=cong_khai) if v.get("wp_id") else wp.tao_sp(payload, cong_khai=cong_khai)
            khoa_tt, khoa = "san_pham", sp.code
            ten = payload["name"]
        else:
            payload = {
                "title": d["tieu_de"],
                "slug": slug(d.get("slug") or d["tieu_de"]),
                "content": d["noi_dung_html"],
                "excerpt": d.get("tom_tat", ""),
                "meta": {
                    "_yoast_wpseo_title": d.get("seo_title", ""),
                    "_yoast_wpseo_metadesc": d.get("seo_description", ""),
                    "_yoast_wpseo_focuskw": d.get("tu_khoa_chinh", ""),
                },
            }
            if self.ch.chuyen_muc_bai:
                cm = tim_danh_muc(self.ch.chuyen_muc_bai, wp.chuyen_muc_bai())
                if cm:
                    payload["categories"] = [cm["id"]]
            anh = self._anh_len_web(v, d.get("alt_anh") or d["tieu_de"], False)
            if anh:
                payload["featured_media"] = anh[0]["id"]  # ảnh đầu làm ảnh đại diện, các ảnh sau chèn vào thân bài
                payload["content"] = dang.chen_anh(payload["content"], anh[1:1 + SO_ANH_TRONG_BAI])
            moi = wp.sua_bai(v["wp_id"], payload) if v.get("wp_id") else wp.tao_bai(payload)
            khoa_tt, khoa = "bai_viet", v["chu_de"]
            ten = d["tieu_de"]
        sua = link_sua(self.ch.wp_url, moi["id"])
        xem = moi.get("permalink") or moi.get("link") or ""
        luc = hd.bay_gio().isoformat(timespec="minutes")

        def ghi(tt):
            tt[khoa_tt][khoa] = {"id": moi["id"], "link": sua, "xem": xem, "ten": ten, "luc": luc, "viec": v["id"]}
            tt["nghi_trung"].pop(khoa, None)

        hd.sua_trang_thai(self.goc, ghi)
        self._cap_nhat(v, hd.DA_DANG, wp_id=moi["id"], link_sua=sua, link_xem=xem, trang_thai_web=moi.get("status", "draft"),
                       dang_luc=luc, loi="")
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua(
            "Sản phẩm" if v["loai"] == "san_pham" else "Bài viết", khoa,
            ("ĐĂNG CÔNG KHAI" if moi.get("status") == "publish" and v.get("cong_khai") else ("VIẾT LẠI" if v.get("wp_id") else "BẢN NHÁP")),
            [f"Duyệt: {v.get('duyet_boi') or '—'} · {sua}", f"Chi phí AI: {v.get('chi_phi', '')}"]))

    def _go_ve_nhap(self, v: dict) -> None:
        """Anh bấm "Gỡ về nháp" sản phẩm máy tự đăng: chỉ đổi trạng thái trên web sang Nháp, không xóa gì."""
        moi = self.wp().an_sp(int(v["wp_id"]))
        self._cap_nhat(v, hd.DA_DANG, go=False, da_go=True, trang_thai_web=moi.get("status", "draft"),
                       go_luc=hd.bay_gio().isoformat(timespec="minutes"), loi="")
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua("Sản phẩm", v.get("ma", ""), "GỠ VỀ NHÁP",
                                                            [f"Gỡ bởi: {v.get('go_boi') or '—'}"]))

    # ---------- làm mới trạng thái trên web ----------
    def lam_moi_web(self) -> None:
        wp = self.wp()
        tt = hd.doc_trang_thai(self.goc)
        ra = {"luc": hd.bay_gio().isoformat(timespec="minutes"), "san_pham": {}, "bai_viet": {}}
        for khoa, ham in (("san_pham", wp.lay_sp_theo_ids), ("bai_viet", wp.lay_bai_theo_ids)):
            ids = sorted({int(x["id"]) for x in tt[khoa].values() if isinstance(x, dict) and x.get("id")})
            if not ids:
                continue
            for it in ham(ids):
                ten = it.get("name") or it.get("title") or ""
                if isinstance(ten, dict):
                    ten = ten.get("raw") or ten.get("rendered") or ""
                ra[khoa][str(it["id"])] = {"ten": ten, "trang_thai": it.get("status", ""),
                                           "xem": it.get("permalink") or it.get("link") or ""}
        hd.ghi_json(hd.file_web(self.goc), ra)
        # Tab Trên web: mọi sản phẩm, bài viết và danh mục trên web (chỉ khi anh bấm Cập nhật từ web).
        dm_sp = gon_danh_muc(wp.danh_muc_sp())
        sp_web = [self._dong_sp(it) for it in wp.tat_ca_sp() if it.get("id")]
        hd.ghi_json(hd.file_sp_web(self.goc), {"luc": ra["luc"], "ds": sp_web, "danh_muc": dm_sp})
        bai_goc = [it for it in wp.tat_ca_bai() if it.get("id")]
        try:  # ảnh đại diện để danh sách hiện ảnh nhỏ và màn Sửa ảnh có ảnh gốc
            anh_dd = wp.lay_anh_theo_ids([int(it.get("featured_media") or 0) for it in bai_goc])
        except LoiWeb as e:
            in_(f"  Không lấy được ảnh đại diện bài viết: {e}")
            anh_dd = {}

        bai_web = [self._dong_bai(it, anh_dd) for it in bai_goc]
        hd.ghi_json(hd.file_bai_web(self.goc), {"luc": ra["luc"], "ds": bai_web, "danh_muc": gon_danh_muc(wp.chuyen_muc_bai())})
        in_(f"Cập nhật từ web: {len(sp_web)} sản phẩm, {len(bai_web)} bài viết")
        self._danh_muc = None
        self.danh_muc()

    def _dong_sp(self, it: dict) -> dict:
        """Một dòng sản phẩm của tab Trên web (dùng chung cho lấy cả loạt và lấy lại 1 sản phẩm)."""
        return {"id": it["id"], "ten": _ten(it), "sku": str(it.get("sku") or ""), "trang_thai": it.get("status", ""),
                "xem": it.get("permalink") or "", "sua": link_sua(self.ch.wp_url, it["id"]),
                "dm": [c["id"] for c in it.get("categories") or [] if isinstance(c, dict) and c.get("id")],
                "gia": str(it.get("regular_price") or it.get("price") or ""),
                "anh": next((m.get("src", "") for m in it.get("images") or [] if isinstance(m, dict)), ""),
                "so_anh": len(it.get("images") or []),
                "anhs": [{"id": int(m["id"]), "src": m.get("src", "")} for m in it.get("images") or []
                         if isinstance(m, dict) and str(m.get("id", "")).isdigit()],
                **({"anhs_mo_ta": anh_trong_bai(it.get("description") or ""), "h2_mo_ta": tieu_de_h2(it.get("description") or "")}
                   if "description" in it else {})}

    def _dong_bai(self, it: dict, anh_dd: dict) -> dict:
        c = it.get("content") or ""
        noi_dung = (c.get("raw") or c.get("rendered") or "") if isinstance(c, dict) else str(c)
        fm = int(it.get("featured_media") or 0)
        return {"id": it["id"], "ten": _ten(it), "trang_thai": it.get("status", ""), "xem": it.get("link") or "",
                "sua": link_sua(self.ch.wp_url, it["id"]), "dm": [int(c) for c in it.get("categories") or [] if str(c).isdigit()],
                "ngay": str(it.get("date") or "")[:10], "co_anh": bool(fm), "anh_id": fm,
                "anh": (anh_dd.get(fm) or {}).get("nho", ""), "anh_goc": (anh_dd.get(fm) or {}).get("src", ""),
                "anhs_bai": anh_trong_bai(noi_dung), "h2_bai": tieu_de_h2(noi_dung), "dan_y": ve_anh.dan_y_bai(noi_dung)}

    def lam_moi_mot(self, loai: str, web_id: int) -> None:
        """Anh mở màn Sửa ảnh / Sửa bằng AI: lấy lại đúng mục đó từ web, ghi đè dòng của nó trong danh sách đã lấy về."""
        wp = self.wp()
        if loai == "san_pham":
            it = next((x for x in wp.lay_sp_theo_ids([web_id]) if x.get("id") == web_id), None)
            dong = self._dong_sp(it) if it else None
        else:
            it = next((x for x in wp.lay_bai_theo_ids([web_id]) if x.get("id") == web_id), None)
            dong = None
            if it:
                fm = int(it.get("featured_media") or 0)
                try:
                    anh_dd = wp.lay_anh_theo_ids([fm]) if fm else {}
                except LoiWeb:
                    anh_dd = {}
                dong = self._dong_bai(it, anh_dd)
        if dong:
            self._sua_ds_web(loai, web_id, **dong, lay_luc=hd.bay_gio().isoformat(timespec="seconds"))

    # ---------- sửa bài / sản phẩm đang có trên web ----------
    def _sua_ds_web(self, loai: str, web_id: int, **them) -> None:
        """Ghi luôn thay đổi vào danh sách đã lấy về để tab Trên web thấy ngay, khỏi đợi lần Cập nhật từ web sau."""
        f = hd.file_sp_web(self.goc) if loai == "san_pham" else hd.file_bai_web(self.goc)
        with hd.khoa(self.goc):
            d = hd.doc_json(f, {})
            if not isinstance(d, dict):
                return
            for it in d.get("ds") or []:
                if isinstance(it, dict) and it.get("id") == web_id:
                    it.update(them)
            hd.ghi_json(f, d)

    def _cay(self, loai: str) -> CayDanhMuc:
        f = hd.file_sp_web(self.goc) if loai == "san_pham" else hd.file_bai_web(self.goc)
        d = hd.doc_json(f, {})
        return CayDanhMuc(d.get("danh_muc") or [] if isinstance(d, dict) else [])

    @staticmethod
    def _hien_tai(loai: str, it: dict) -> dict:
        if loai == "san_pham":
            meta = {m.get("key"): m.get("value") for m in it.get("meta_data") or [] if isinstance(m, dict)}
            anh = [m for m in it.get("images") or [] if isinstance(m, dict)]
            return {"ten_web": _ten(it), "slug": it.get("slug", ""), "mo_ta_ngan_html": it.get("short_description") or "",
                    "mo_ta_html": it.get("description") or "", "seo_title": str(meta.get("_yoast_wpseo_title") or ""),
                    "seo_description": str(meta.get("_yoast_wpseo_metadesc") or ""), "tu_khoa_chinh": str(meta.get("_yoast_wpseo_focuskw") or ""),
                    "alt_anh": (anh[0].get("alt") if anh else "") or _ten(it), "can_kiem_tra": [],
                    "danh_muc": ", ".join(c.get("name", "") for c in it.get("categories") or [] if isinstance(c, dict))}

        def raw(k):
            x = it.get(k) or ""
            return (x.get("raw") or x.get("rendered") or "") if isinstance(x, dict) else str(x)

        yoast = it.get("yoast_head_json") or {}
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        return {"tieu_de": _ten(it), "slug": it.get("slug", ""), "tom_tat": raw("excerpt"), "noi_dung_html": raw("content"),
                "seo_title": str(meta.get("_yoast_wpseo_title") or yoast.get("title") or ""),
                "seo_description": str(meta.get("_yoast_wpseo_metadesc") or yoast.get("description") or ""),
                "tu_khoa_chinh": str(meta.get("_yoast_wpseo_focuskw") or ""), "alt_anh": _ten(it), "the": [], "can_kiem_tra": []}

    def _anh_tu_web(self, v: dict, loai: str, it: dict) -> list[Path]:
        """Không có ảnh mới thì tải ảnh đang có trên web về để xử lý lại (nền trắng, logo)."""
        wp = self.wp()
        if loai == "san_pham":
            urls = [m.get("src", "") for m in it.get("images") or [] if isinstance(m, dict)][:6]
        else:
            urls = [wp.lay_anh(it["featured_media"]).get("source_url", "")] if it.get("featured_media") else []
        thu_muc = hd.thu_muc_mot_viec(self.goc, v["id"])
        ra = []
        for i, u in enumerate(u for u in urls if u):
            p = thu_muc / f"web-{i + 1}{Path(u.split('?')[0]).suffix.lower() or '.jpg'}"
            p.write_bytes(wp.tai_ve(u))
            ra.append(p)
        return ra

    def _soan_sua_web(self, v: dict) -> None:
        loai, web_id, sua = v["loai"], int(v["wp_id"]), v.get("sua") or {}
        wp = self.wp()
        it = wp.lay_sp(web_id) if loai == "san_pham" else wp.lay_bai(web_id)
        ht = self._hien_tai(loai, it)
        sp = self.lay_san_pham(v["ma"]) if v.get("ma") else None
        d, kq, nv = dict(ht), None, None
        # TUẤN 25/11: AI chỉ viết lại chữ; ảnh trong mô tả / thân bài tách ra trước, viết xong đặt lại đúng chỗ cũ.
        khoa_nd = "mo_ta_html" if loai == "san_pham" else "noi_dung_html"
        gui, nhom_anh = dict(ht), []
        if sua.get("noi_dung"):
            gui[khoa_nd], nhom_anh = giu_anh.tach_anh(ht.get(khoa_nd, ""))
        if sua.get("noi_dung") or sua.get("seo"):
            if v.get("cach_viet") == "mau":
                raise RuntimeError("Sửa bằng AI cần AI tự động hoặc ChatGPT web.")
            nv = self.nguoi_viet(v)
            ghi_chu = v.get("ghi_chu") or ""
            kq = self._goi_ai(v, nv, (lambda: nv.sua_san_pham(gui, sp, ghi_chu, self.ch.hotline)) if loai == "san_pham"
                              else (lambda: nv.sua_bai(gui, ghi_chu, self.ch.hotline)))
            if kq is None:
                return
            moi = kq.du_lieu
            noi = ("ten_web", "mo_ta_ngan_html", "mo_ta_html", "alt_anh") if loai == "san_pham" else ("tieu_de", "tom_tat", "noi_dung_html", "alt_anh")
            if sua.get("noi_dung"):
                d.update({k: moi.get(k, d.get(k, "")) for k in noi})
                d[khoa_nd] = giu_anh.dat_lai_anh(giu_anh.tach_anh(d.get(khoa_nd, ""))[0], nhom_anh)
            if sua.get("seo"):
                d.update({k: moi.get(k, "") for k in ("seo_title", "seo_description", "tu_khoa_chinh")})
            d["can_kiem_tra"] = moi.get("can_kiem_tra", [])
        anh_ds, files = [], []
        if sua.get("anh"):
            files = self._anh_goc(v) if (v.get("anh_goc") or v.get("ma")) else []
            if not files:
                files = self._anh_tu_web(v, loai, it)
            if not files:
                raise RuntimeError("Trên web chưa có ảnh để xử lý lại. Chụp hoặc chọn ảnh mới ở màn Sửa bằng AI.")
            tach = loai == "san_pham" and self.ch.tach_nen and v.get("tach_nen", True)
            files = files[:6 if loai == "san_pham" else SO_ANH_BAI_VIET]
            anh_ds = dang.xu_ly_anh(self.ch, slug(ht.get("slug") or ht.get("ten_web") or ht.get("tieu_de"), 60) or f"web-{web_id}",
                                    files, tach, logo=not v.get("da_co_logo"))
        cay = self._cay(loai)
        dm_id = v.get("danh_muc_id")
        anh_cu = []
        if sua.get("anh"):
            if loai == "san_pham":
                anh_cu = [{"id": int(m["id"]), "src": m.get("src", "")} for m in it.get("images") or [] if isinstance(m, dict) and m.get("id")]
            elif it.get("featured_media"):
                anh_cu = [{"id": int(it["featured_media"]), "src": wp.lay_anh(it["featured_media"]).get("source_url", "")}]
        self._cap_nhat(
            v, hd.XEM_TRUOC, noi_dung=d, anh_cu=anh_cu, anh_web=[a for a, _ in anh_ds], anh_nguon=[str(f) for f in files],
            anh_giu=giu_anh.nguon_anh(ht.get(khoa_nd, "")) if sua.get("noi_dung") else [],
            so_anh_bst=len(it.get("images") or []) if loai == "san_pham" else int(bool(it.get("featured_media"))),
            chi_phi=kq.mo_ta_chi_phi if kq else "0đ", model=getattr(nv, "model", "") if nv else "không dùng AI",
            ghi_chu_ai=kq.ghi_chu if kq else [], can_kiem_tra=d.get("can_kiem_tra", []),
            gia=(dang.gia_web(sp, self.ch) if sp else re.sub(r"\D", "", str(it.get("regular_price") or ""))) if loai == "san_pham" else "",
            danh_muc=cay.duong(dm_id) if dm_id else "", link_xem=it.get("permalink") or it.get("link") or "",
            link_sua=link_sua(self.ch.wp_url, web_id), ten=ht.get("ten_web") or ht.get("tieu_de") or v.get("ten", ""), loi="",
        )

    def _dang_sua_web(self, v: dict) -> None:
        wp, loai, web_id, sua, d = self.wp(), v["loai"], int(v["wp_id"]), v.get("sua") or {}, v["noi_dung"]
        if sua.get("noi_dung"):
            mat = giu_anh.anh_bi_mat(v.get("anh_giu") or [], d.get("mo_ta_html" if loai == "san_pham" else "noi_dung_html", ""))
            if mat:
                raise RuntimeError(f"Mô tả mới thiếu {len(mat)} ảnh so với web; chưa ghi đè. Bấm Viết lại hoặc dán lại dòng ảnh.")
        dm_id = v.get("danh_muc_id")
        anh = self._anh_len_web(v, d.get("alt_anh") or d.get("ten_web") or d.get("tieu_de") or "", False) if sua.get("anh") else []
        payload: dict = {}
        if loai == "san_pham":
            if sua.get("noi_dung"):
                payload.update(name=d["ten_web"], description=d["mo_ta_html"], short_description=d["mo_ta_ngan_html"])
            if sua.get("seo"):
                payload["meta_data"] = dang.meta_seo(d)
            if anh:
                payload["images"] = [{"id": m["id"]} for m in anh]
                payload["description"] = dang.chen_anh(payload.get("description", d.get("mo_ta_html", "")), anh[1:1 + SO_ANH_TRONG_BAI])
            gia = "" if v.get("tu_dang") else re.sub(r"\D", "", str(v.get("gia") or ""))
            if gia and int(gia) > 0:
                payload["regular_price"] = gia
            if dm_id:
                payload["categories"] = [{"id": int(dm_id)}]
            moi = wp.sua_sp(web_id, payload)
        else:
            if sua.get("noi_dung"):
                payload.update(title=d["tieu_de"], content=d["noi_dung_html"], excerpt=d.get("tom_tat", ""))
            if sua.get("seo"):
                payload["meta"] = {"_yoast_wpseo_title": d.get("seo_title", ""), "_yoast_wpseo_metadesc": d.get("seo_description", ""),
                                   "_yoast_wpseo_focuskw": d.get("tu_khoa_chinh", "")}
            if anh:
                payload["featured_media"] = anh[0]["id"]
                payload["content"] = dang.chen_anh(payload.get("content", d.get("noi_dung_html", "")), anh[1:1 + SO_ANH_TRONG_BAI])
            if dm_id:
                payload["categories"] = [int(dm_id)]
            moi = wp.sua_bai(web_id, payload)
        luc = hd.bay_gio().isoformat(timespec="minutes")
        doi = {"ten": _ten(moi) or v.get("ten", "")}
        if dm_id:
            doi["dm"] = [int(dm_id)]
        if anh and loai == "san_pham":
            doi.update(anh=anh[0].get("url", ""), so_anh=len(anh))
        if anh and loai == "san_pham":
            doi["anhs"] = [{"id": m["id"], "src": m.get("url", "")} for m in anh]
        self._sua_ds_web(loai, web_id, **doi)
        xoa = self._xoa_anh_cu(web_id, v.get("anh_cu") or [], {m["id"] for m in anh}, payload.get("description") or payload.get("content") or "",
                               san_pham=loai == "san_pham") if anh else {}
        self._cap_nhat(v, hd.DA_DANG, link_sua=link_sua(self.ch.wp_url, web_id), link_xem=moi.get("permalink") or moi.get("link") or "",
                       trang_thai_web=moi.get("status", ""), dang_luc=luc, loi="", **xoa)
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua("Sản phẩm" if loai == "san_pham" else "Bài viết", v.get("ten", str(web_id)),
                                                            "SỬA BẰNG AI", [f"Duyệt: {link_sua(self.ch.wp_url, web_id)}"]))

    # ---------- bài mạng xã hội (TUẤN duyệt mẫu M1–M3, D1–D2 ngày 07/11/2026) ----------
    def _soan_mxh(self, v: dict) -> None:
        """Lấy bài/sản phẩm trên web, AI viết 3 bản (Facebook, Zalo OA, Google Business), rồi ghép ảnh có chữ.
        chi_ghep_anh: anh đổi chữ trên ảnh hoặc mẫu ở màn xem trước, chỉ ghép lại ảnh, không gọi AI."""
        nguon_loai, web_id = v["nguon_loai"], int(v["wp_id"])
        d, kq, nv, it = dict(v.get("noi_dung") or {}), None, None, None
        ten, link = v.get("ten", ""), v.get("link_xem", "")
        if not (v.get("chi_ghep_anh") and d):
            wp = self.wp()
            it = wp.lay_sp(web_id) if nguon_loai == "san_pham" else wp.lay_bai(web_id)
            ht = self._hien_tai(nguon_loai, it)
            ten = ht.get("ten_web") or ht.get("tieu_de") or ten
            link = it.get("permalink") or it.get("link") or link
            html = (ht.get("mo_ta_ngan_html", "") + "\n" + ht.get("mo_ta_html", "")) if nguon_loai == "san_pham" \
                else (ht.get("tom_tat", "") + "\n" + ht.get("noi_dung_html", ""))
            nguon = {"loai": nguon_loai, "ten": ten, "link": link, "noi_dung": chu_tu_html(html)}
            nv = self.nguoi_viet(v)
            kq = self._goi_ai(v, nv, lambda: nv.viet_mxh(nguon, v.get("ghi_chu") or "", self.ch.hotline))
            if kq is None:
                return
            d = kq.du_lieu
        chu = v.get("chu_anh") or d.get("chu_anh") or ten
        files = self._anh_goc(v)
        if not files and v.get("mau") in ("san_pham", "meo"):
            files = [Path(p) for p in v.get("anh_tu_web") or [] if Path(p).exists()]
            if not files and self.co_wp:
                try:
                    files = self._anh_tu_web(v, nguon_loai, it or (self.wp().lay_sp(web_id) if nguon_loai == "san_pham"
                                                                  else self.wp().lay_bai(web_id)))[:1]
                except Exception as exc:  # noqa: BLE001 — không tải được ảnh web thì vẫn ra ảnh nền xanh có chữ
                    in_(f"  Không tải được ảnh trên web: {exc}")
        thu_muc = hd.thu_muc_mot_viec(self.goc, v["id"])
        lan = int(v.get("lan_ghep") or 0) + 1
        ra = []
        for co in (("vuong", "doc") if v.get("co") == "ca_hai" else (v.get("co") if v.get("co") in anh_mxh.CO else "vuong",)):
            ten_file = f"mxh-{co}-{lan}.jpg"
            (thu_muc / ten_file).write_bytes(anh_mxh.ghep(v.get("mau") or "san_pham", co, chu, files, self.ch.hotline,
                                                          self.ch.thu_muc / "mau-anh"))
            ra.append(ten_file)
        for cu in v.get("anh_mxh") or []:
            if cu not in ra and hd.TEN_FILE_RE.match(cu):
                (thu_muc / cu).unlink(missing_ok=True)
        them = dict(noi_dung=d, anh_mxh=ra, chu_anh=chu, lan_ghep=lan, chi_ghep_anh=False, ten=ten, link_xem=link,
                    anh_tu_web=[str(f) for f in files if not v.get("anh_goc")], loi="")
        if kq is not None:
            them.update(chi_phi=kq.mo_ta_chi_phi, model=getattr(nv, "model", ""), ghi_chu_ai=kq.ghi_chu,
                        can_kiem_tra=d.get("can_kiem_tra", []), kenh_da_dang={})
        self._cap_nhat(v, hd.XEM_TRUOC, **them)

    # ---------- sửa ảnh riêng (không AI) ----------
    def _anh_dung_o_sp_khac(self, web_id: int) -> set[int]:
        d = hd.doc_json(hd.file_sp_web(self.goc), {})
        ra: set[int] = set()
        for it in (d.get("ds") or []) if isinstance(d, dict) else []:
            if isinstance(it, dict) and it.get("id") != web_id:
                ra |= {int(m["id"]) for m in it.get("anhs") or [] if isinstance(m, dict) and str(m.get("id", "")).isdigit()}
        return ra

    def _xoa_anh_cu(self, web_id: int, cu: list[dict], moi_ids: set[int], noi_dung_moi: str, san_pham: bool = True) -> dict:
        """Ghi ảnh mới xong mới xóa ảnh cũ. Ảnh còn dùng ở sản phẩm, bài hay trang khác (hoặc vẫn nằm trong mô tả mới) thì giữ."""
        wp = self.wp()
        khac = self._anh_dung_o_sp_khac(web_id) if san_pham else set()
        da_xoa, giu = 0, 0
        for m in cu:
            mid, src = int(m.get("id") or 0), str(m.get("src") or "")
            if not mid or mid in moi_ids:
                continue
            ten = src.rsplit("/", 1)[-1].split("?")[0]
            goc = re.sub(r"\.[a-z0-9]+$", "", ten, flags=re.I)
            try:
                trong_mo_ta = bool(goc) and re.search("/" + re.escape(goc) + r"(-\d+x\d+)?\.", noi_dung_moi or "")
                if mid in khac or trong_mo_ta or wp.anh_con_dung(ten or str(mid), web_id):
                    giu += 1
                    continue
                wp.xoa_anh(mid)
                da_xoa += 1
            except LoiWeb as e:  # xóa lỗi không làm hỏng việc đã ghi xong
                in_(f"  Không xóa được ảnh cũ {mid}: {e}")
                giu += 1
        return {"so_anh_xoa": da_xoa, "so_anh_giu": giu}

    def _anh_tren_web(self, v: dict) -> tuple[dict, dict[int, str], list[dict]]:
        """Bài/sản phẩm hiện trên web, ảnh trên web theo media id, và (bài viết) ảnh trong thân bài."""
        wp, web_id = self.wp(), int(v["wp_id"])
        if v.get("loai") == "bai_viet":
            it = wp.lay_bai(web_id)
            c = it.get("content") or ""
            html = (c.get("raw") or c.get("rendered") or "") if isinstance(c, dict) else str(c)
            trong_bai = anh_trong_bai(html, toi_da=50)
            tren_web = {int(m["id"]): m["src"] for m in trong_bai if m.get("id")}
            fm = int(it.get("featured_media") or 0)
            if fm:
                tren_web.setdefault(fm, (wp.lay_anh_theo_ids([fm]).get(fm) or {}).get("src", ""))
            return it, tren_web, trong_bai
        it = wp.lay_sp(web_id)
        return it, {int(m["id"]): m.get("src", "") for m in it.get("images") or [] if isinstance(m, dict) and m.get("id")}, []

    def _soan_sua_anh(self, v: dict) -> None:
        """Ảnh anh không đụng tới thì không tải về, dùng lại đúng ảnh đó; ảnh có chỉnh (hoặc ảnh mới) thì đặt vào khung web
        theo thông số anh chỉnh trên màn (căn giữa, xoay, phóng, lật, logo). Việc cũ còn ghi che_do thì xử lý kiểu cũ."""
        wp, web_id = self.wp(), int(v["wp_id"])
        bai = v.get("loai") == "bai_viet"
        it, tren_web, _ = self._anh_tren_web(v)
        thu_muc = hd.thu_muc_mot_viec(self.goc, v["id"])
        goc_ten = slug(_ten(it), 50) or f"{'bai' if bai else 'sp'}-{web_id}"
        duoi = "jpg" if self.ch.anh_dinh_dang == "jpg" else "webp"
        W, H = anh_mod.KHUNG_BAI if bai else (self.ch.anh_kich_thuoc, self.ch.anh_kich_thuoc)
        logo = anh_mod.LOGO_MAC_DINH if v.get("logo", True) else None
        self.ch.anh_da_xu_ly.mkdir(parents=True, exist_ok=True)
        ket = []
        for i, a in enumerate(v.get("anh") or [], 1):
            kieu_cu = "bien" not in a
            che_do = (a.get("che_do") if a.get("che_do") in ("tach_nen", "nen_trang", "giu") else "tach_nen") if kieu_cu else ""
            giu = che_do == "giu" if kieu_cu else not a.get("sua")
            k = {"che_do": che_do, "nguon": a.get("nguon"), "vai": a.get("vai", ""), "media_id": None, "truoc": "", "truoc_file": "",
                 "sau": "", "goc": "", "vi_tri": a.get("vi_tri", "")}
            if a.get("nguon") == "web":
                mid = int(a["media_id"])
                src = tren_web.get(mid) or a.get("src", "")
                k.update(media_id=mid, truoc=src)
                if giu:
                    ket.append(k)
                    continue
                f = thu_muc / f"web-{i}{Path(src.split('?')[0]).suffix.lower() or '.jpg'}"
                f.write_bytes(wp.tai_ve(src))
            else:
                so = int(a.get("so") or 0)
                goc_ds = v.get("anh_goc") or []
                f = thu_muc / (goc_ds[so - 1] if 0 < so <= len(goc_ds) else "")
                if not hd.TEN_FILE_RE.match(f.name) or not f.is_file():
                    continue
                k["truoc_file"] = f.name
                ten_goc = f"{goc_ten}-{v['id'][-6:]}-{i}-goc.{duoi}"
                (self.ch.anh_da_xu_ly / ten_goc).write_bytes(anh_mod.giu_nguyen(f, dinh_dang=self.ch.anh_dinh_dang))
                k["goc"] = ten_goc
                if kieu_cu and giu:
                    ket.append(k)
                    continue
            if kieu_cu:
                data = anh_mod.xu_ly(f, tach_nen=che_do == "tach_nen" and self.ch.tach_nen, kich_thuoc=self.ch.anh_kich_thuoc,
                                     dinh_dang=self.ch.anh_dinh_dang, logo=logo)
            else:
                kw, kh = anh_mod.KHUNG_BAI if a.get("vai") == "mo_ta" else (W, H)  # ảnh trong mô tả sản phẩm: khung ngang
                data = anh_mod.dat_khung(f, kw, kh, a.get("bien"), logo=logo, logo_goc=v.get("logo_goc", "phai"), dinh_dang=self.ch.anh_dinh_dang)
            ten = f"{goc_ten}-{v['id'][-6:]}-{i}.{duoi}"
            (self.ch.anh_da_xu_ly / ten).write_bytes(data)
            k["sau"] = ten
            k["ten_web"] = f"{goc_ten}-{i}.{duoi}"  # TUẤN 02/11: tên file trên web gọn, không kèm mã việc
            ket.append(k)
        if not ket:
            raise RuntimeError("Không còn ảnh nào để ghi. Mở lại Sửa ảnh, giữ hoặc thêm ít nhất 1 ảnh.")
        link_xem = (it.get("link") if bai else it.get("permalink")) or ""
        self._cap_nhat(v, hd.XEM_TRUOC, ket_anh=ket, anh_web=[k["sau"] or k["goc"] for k in ket if k["sau"] or k["goc"]],
                       anh_cu=[{"id": i, "src": s} for i, s in tren_web.items()], ten=_ten(it) or v.get("ten", ""), link_xem=link_xem,
                       link_sua=link_sua(self.ch.wp_url, web_id), chi_phi="0đ", model="không dùng AI", loi="")

    def _tai_anh_len(self, k: dict, i: int, alt: str) -> dict:
        """Ảnh giữ nguyên trên web thì dùng lại; ảnh đã xử lý (hoặc ảnh gốc anh chọn dùng) thì tải lên thư viện ảnh."""
        dung_goc = k.get("dung") == "goc" or not k.get("sau")
        if k.get("media_id") and dung_goc:
            return {"id": int(k["media_id"]), "url": k.get("truoc", ""), "alt": alt, "moi": False}
        ten = k.get("goc") if dung_goc else k.get("sau")
        p = self.ch.anh_da_xu_ly / str(ten or "")
        if not ten or not p.is_file():
            raise RuntimeError(f"Thiếu ảnh {i + 1} đã xử lý trên Z2. Bấm Soạn lại.")
        data, mime = p.read_bytes(), anh_mod.mime("jpg" if p.suffix == ".jpg" else "webp")
        wp = self.wp()
        ten_web = k.get("ten_web") if not dung_goc and k.get("ten_web") else p.name
        try:
            m = wp.tai_anh(data, ten_web, mime, alt=alt)
        except LoiWeb as e:
            if p.suffix != ".webp" or e.status not in (400, 415, 500):
                raise
            m = wp.tai_anh(anh_mod.giu_nguyen(data, canh_toi_da=4000, dinh_dang="jpg"), Path(ten_web).stem + ".jpg", "image/jpeg", alt=alt)
        return {"id": int(m["id"]), "url": str(m.get("source_url") or ""), "alt": alt, "moi": True}

    @staticmethod
    def _alt_nhom(ten: str, vai: str, so: int = 1, muc: str = "") -> str:
        """Alt theo nhóm (TUẤN 02/11): đại diện = tên; album = tên + góc N; ảnh trong mô tả/bài = tên – mục H2."""
        if vai == "dai_dien":
            return ten
        if vai == "album":
            return f"{ten} góc {so}" if so > 1 else ten
        return f"{ten} – {muc}" if muc else f"{ten} – minh họa"

    def _sua_trong_bai(self, html: str, v: dict, ket: list[tuple[int, dict]], alt: str) -> tuple[str, int]:
        """Ảnh trong mô tả / thân bài (TUẤN duyệt mẫu D8/8 ngày 02/11/2026): bỏ ảnh anh bỏ, thay tại chỗ ảnh đã chỉnh,
        ảnh mới đặt dưới mục H2 anh chọn (không chọn thì cuối). Chữ giữ nguyên. Alt = tên – mục H2 chứa ảnh."""
        for src in v.get("bo_trong_bai") or []:
            html = xoa_anh_trong_bai(html, src)
        h2 = v.get("h2") or []
        so_moi = 0
        moi = []
        for i, k in ket:
            vt = str(k.get("vi_tri", ""))
            if k.get("nguon") == "web":
                muc = h2_truoc(html, k.get("truoc", ""))
            else:
                muc = h2[int(vt)] if vt.isdigit() and int(vt) < len(h2) else ""
            a = self._alt_nhom(alt, "mo_ta", muc=muc)
            if k.get("nguon") == "web" and (k.get("dung") == "goc" or not k.get("sau")):
                if v.get("cap_nhat_alt"):
                    html = doi_alt_trong_bai(html, k.get("truoc", ""), a)
                continue
            m = self._tai_anh_len(k, i, a)
            so_moi += m["moi"]
            if k.get("nguon") == "web":
                if m["moi"]:
                    html = thay_anh_trong_bai(html, k.get("truoc", ""), m["url"], int(k.get("media_id") or 0), m["id"])
                html = doi_alt_trong_bai(html, m["url"] or k.get("truoc", ""), a)
            else:
                moi.append((vt, m))
        for vt, m in reversed(moi):  # đặt từ dưới lên để vị trí mục H2 phía trên không lệch
            html = chen_sau_h2(html, dang._the_anh(m), vt)
        return html, so_moi

    def _dang_sua_anh(self, v: dict) -> None:
        if v.get("loai") == "bai_viet":
            return self._dang_sua_anh_bai(v)
        if any(k.get("vai") in ("dai_dien", "album", "mo_ta") for k in v.get("ket_anh") or []):
            return self._dang_sua_anh_3_nhom(v)
        wp, web_id = self.wp(), int(v["wp_id"])
        alt = v.get("ten") or ""
        anh = [self._tai_anh_len(k, i, alt if i == 0 else f"{alt} {i + 1}") for i, k in enumerate(v.get("ket_anh") or [])]
        payload: dict = {"images": [{"id": m["id"]} for m in anh]}
        if v.get("chen_mo_ta", True):
            it = wp.lay_sp(web_id)
            mo_ta = re.sub(r'<figure class="td-anh">.*?</figure>', "", it.get("description") or "", flags=re.S)
            payload["description"] = dang.chen_anh(mo_ta, anh[:SO_ANH_TRONG_BAI])
        moi = wp.sua_sp(web_id, payload)
        self._sua_ds_web("san_pham", web_id, anh=anh[0]["url"] if anh else "", so_anh=len(anh),
                         anhs=[{"id": m["id"], "src": m["url"]} for m in anh])
        xoa = self._xoa_anh_cu(web_id, v.get("anh_cu") or [], {m["id"] for m in anh}, payload.get("description", "")) \
            if v.get("xoa_cu", True) else {}
        self._cap_nhat(v, hd.DA_DANG, so_anh_moi=len(anh), link_xem=moi.get("permalink") or v.get("link_xem", ""),
                       trang_thai_web=moi.get("status", ""), dang_luc=hd.bay_gio().isoformat(timespec="minutes"), loi="", **xoa)
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua("Sản phẩm", v.get("ten", str(web_id)), "SỬA ẢNH",
                                                            [f"{len(anh)} ảnh, xóa {xoa.get('so_anh_xoa', 0)} ảnh cũ"]))

    def _dang_sua_anh_3_nhom(self, v: dict) -> None:
        """Sản phẩm 3 nhóm: ảnh đại diện + album thành images (đại diện đứng đầu); ảnh mô tả chỉ nằm trong mô tả."""
        wp, web_id = self.wp(), int(v["wp_id"])
        alt = v.get("ten") or ""
        ket = list(enumerate(v.get("ket_anh") or []))
        sp_anh = sorted([(i, k) for i, k in ket if k.get("vai") != "mo_ta"], key=lambda x: 0 if x[1].get("vai") == "dai_dien" else 1)
        anh = []
        so_alt = 0
        khac = self._anh_dung_o_sp_khac(web_id) if v.get("cap_nhat_alt") else set()
        for n, (i, k) in enumerate(sp_anh):
            a = self._alt_nhom(alt, "dai_dien" if n == 0 else "album", n + 1)
            m = self._tai_anh_len(k, i, a)
            if not m["moi"] and v.get("cap_nhat_alt") and m["id"] not in khac:
                try:  # ảnh giữ nguyên: chỉ đổi chữ alt; ảnh dùng chung với sản phẩm khác thì để yên
                    wp.sua_alt(m["id"], a)
                    so_alt += 1
                except LoiWeb as e:
                    in_(f"  Không đổi được alt ảnh {m['id']}: {e}")
            anh.append(m)
        if not anh:
            raise RuntimeError("Sản phẩm cần ít nhất 1 ảnh đại diện. Mở lại Sửa ảnh.")
        payload: dict = {"images": [{"id": m["id"]} for m in anh]}
        mo_ta = [(i, k) for i, k in ket if k.get("vai") == "mo_ta"]
        so_mo_ta = 0
        cu = wp.lay_sp(web_id).get("description") or ""
        if mo_ta or v.get("bo_trong_bai") or v.get("cap_nhat_alt"):
            moi_html, so_mo_ta = self._sua_trong_bai(cu, v, mo_ta, alt)
            if moi_html != cu:
                payload["description"] = moi_html
        moi = wp.sua_sp(web_id, payload)
        them = {}
        if "description" in payload:
            them = {"anhs_mo_ta": anh_trong_bai(payload["description"]), "h2_mo_ta": tieu_de_h2(payload["description"])}
        self._sua_ds_web("san_pham", web_id, anh=anh[0]["url"], so_anh=len(anh), anhs=[{"id": m["id"], "src": m["url"]} for m in anh], **them)
        xoa = self._xoa_anh_cu(web_id, v.get("anh_cu") or [], {m["id"] for m in anh},
                               payload.get("description", cu)) if v.get("xoa_cu", True) else {}
        so = sum(m["moi"] for m in anh) + so_mo_ta
        self._cap_nhat(v, hd.DA_DANG, so_anh_moi=so, so_alt=so_alt, link_xem=moi.get("permalink") or v.get("link_xem", ""),
                       trang_thai_web=moi.get("status", ""), dang_luc=hd.bay_gio().isoformat(timespec="minutes"), loi="", **xoa)
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua("Sản phẩm", v.get("ten", str(web_id)), "SỬA ẢNH",
                                                            [f"{len(anh)} ảnh sản phẩm, {so_mo_ta} ảnh mới trong mô tả, "
                                                             f"bỏ {len(v.get('bo_trong_bai') or [])} ảnh trong mô tả, xóa {xoa.get('so_anh_xoa', 0)} ảnh cũ"]))

    def _dang_sua_anh_bai(self, v: dict) -> None:
        """Bài viết: thay ảnh đại diện, đổi ảnh trong thân bài tại chỗ, ảnh mới thêm vào cuối bài. Không xóa ảnh cũ
        (ảnh bài viết hay dùng lại ở bài khác), giữ nguyên chữ và trạng thái bài."""
        wp, web_id = self.wp(), int(v["wp_id"])
        alt = v.get("ten") or ""
        it = wp.lay_bai(web_id)
        c = it.get("content") or ""
        html = (c.get("raw") or c.get("rendered") or "") if isinstance(c, dict) else str(c)
        dai_dien, so_moi = None, 0
        trong_bai = []
        for i, k in enumerate(v.get("ket_anh") or []):
            if k.get("vai") != "dai_dien":
                trong_bai.append((i, k))
                continue
            if k.get("nguon") == "web" and (k.get("dung") == "goc" or not k.get("sau")):  # ảnh trên web giữ nguyên
                if k.get("media_id"):
                    dai_dien = {"id": int(k["media_id"]), "url": k.get("truoc", "")}
                    if v.get("cap_nhat_alt"):
                        try:
                            wp.sua_alt(int(k["media_id"]), alt)
                        except LoiWeb as e:
                            in_(f"  Không đổi được alt ảnh đại diện: {e}")
                continue
            dai_dien = self._tai_anh_len(k, i, alt)
            so_moi += dai_dien["moi"]
        html, so_bai = self._sua_trong_bai(html, v, trong_bai, alt)
        so_moi += so_bai
        payload: dict = {"content": html, "featured_media": dai_dien["id"] if dai_dien else 0}
        moi = wp.sua_bai(web_id, payload)
        self._sua_ds_web("bai_viet", web_id, co_anh=bool(dai_dien), anh_id=dai_dien["id"] if dai_dien else 0,
                         anh=dai_dien["url"] if dai_dien else "", anh_goc=dai_dien["url"] if dai_dien else "",
                         anhs_bai=anh_trong_bai(html))
        self._cap_nhat(v, hd.DA_DANG, so_anh_moi=so_moi, link_xem=moi.get("link") or v.get("link_xem", ""),
                       trang_thai_web=moi.get("status", ""), dang_luc=hd.bay_gio().isoformat(timespec="minutes"), loi="",
                       so_anh_xoa=0, so_anh_giu=0)
        dang.ghi_ket_qua(self.ch.ket_qua, dang.dong_ket_qua("Bài viết", v.get("ten", str(web_id)), "SỬA ẢNH", [f"{so_moi} ảnh mới"]))

    # ---------- xếp danh mục bằng AI ----------
    def _soan_xep(self, v: dict) -> None:
        loai, muc = v["loai"], [m for m in v.get("muc") or [] if isinstance(m, dict) and m.get("id")]
        cay = self._cay(loai)
        lua = cay.lua_chon()
        if not lua:
            raise RuntimeError("Chưa có danh mục trên web. Bấm Cập nhật từ web trước.")
        from .viet_bai import NguoiVietChatGPTWeb, chon_nguoi_viet

        if v.get("cach_viet") == "codex" and self._nguoi_viet is None:
            nv = NguoiVietChatGPTWeb(hd.thu_muc_mot_viec(self.goc, v["id"]))
        else:
            if not ten_ai(self.ch) and self._nguoi_viet is None:
                raise RuntimeError("Xếp danh mục cần khóa AI (OPENAI_API_KEY hoặc ANTHROPIC_API_KEY) hoặc Codex trên máy chủ.")
            nv = self._nguoi_viet or chon_nguoi_viet(self.ch)
        kq = self._goi_ai(v, nv, lambda: nv.xep_danh_muc(loai, muc, [p for _, p in lua]))
        if kq is None:
            return
        theo_duong = {p: i for i, p in lua}
        goi_y = {int(x.get("id", 0)): x for x in kq.du_lieu.get("ket_qua") or [] if isinstance(x, dict)}
        de_xuat = []
        for m in muc:
            g = goi_y.get(int(m["id"])) or {}
            dm_id = theo_duong.get(str(g.get("danh_muc") or "").strip())
            de_xuat.append({"id": int(m["id"]), "ten": m.get("ten", ""), "dm_id": dm_id, "chac": bool(g.get("chac")) and bool(dm_id)})
        self._cap_nhat(v, hd.XEM_TRUOC, de_xuat=de_xuat, chi_phi=kq.mo_ta_chi_phi, model=getattr(nv, "model", ""), loi="")

    def _dang_xep(self, v: dict) -> None:
        wp, loai = self.wp(), v["loai"]
        ghi = [(int(x["id"]), int(x["dm_id"])) for x in v.get("ghi") or [] if x.get("id") and x.get("dm_id")]
        if loai == "san_pham":
            so = wp.doi_danh_muc_sp([(i, [dm]) for i, dm in ghi])
        else:
            so = 0
            for i, dm in ghi:
                wp.doi_chuyen_muc_bai(i, [dm])
                so += 1
        for i, dm in ghi:
            self._sua_ds_web(loai, i, dm=[dm])
        self._cap_nhat(v, hd.DA_DANG, so_da_ghi=so, dang_luc=hd.bay_gio().isoformat(timespec="minutes"), loi="")
        in_(f"Xếp danh mục: ghi {so} {'sản phẩm' if loai == 'san_pham' else 'bài viết'}")

    def _dang_ghi_sku(self, v: dict) -> None:
        """Ghép mã (D7): ghi mã TD vào ô SKU của sản phẩm web. Lỗi từng dòng (mã trùng) ghi lại, không làm hỏng cả việc."""
        ghi = [x for x in v.get("ghi") or [] if str(x.get("id", "")).isdigit() and "ma" in x]  # ma "" = xóa ô SKU (bỏ ghép)
        # Web lỗi giữa chừng thì cả việc báo Lỗi; ghi lại cùng mã vào cùng sản phẩm không sao nên bấm Thử lại là được.
        kq = self.wp().ghi_sku([(int(x["id"]), str(x["ma"])) for x in ghi])
        loi = []
        so = 0
        for x in ghi:
            ly_do = kq.get(int(x["id"]), "Web không trả lời")
            if ly_do:
                if "sku" in ly_do.lower() or "duplicat" in ly_do.lower():
                    ly_do = f"Mã {x['ma']} đã gắn cho sản phẩm khác trên web"
                loi.append({**x, "loi": ly_do})
            else:
                so += 1
                self._sua_ds_web("san_pham", int(x["id"]), sku=str(x["ma"]))
        self._cap_nhat(v, hd.DA_DANG, so_da_ghi=so, loi_ghi=loi, dang_luc=hd.bay_gio().isoformat(timespec="minutes"), loi="")
        in_(f"Ghi mã TD lên web: {so} được, {len(loi)} lỗi")

    # ---------- lịch tự soạn ----------
    def hang_moi_nhap(self) -> list[tuple[str, str]]:
        """[(mã, tên)] hàng mới nhập 30 ngày còn tồn, mới nhất trước (database chỉ đọc)."""
        if self._hang_moi is not None:
            return self._hang_moi()
        if self._ket_noi_db:
            return []
        from .du_lieu import hang_moi_nhap, ket_noi

        with ket_noi(self.ch.database_url) as conn:
            return hang_moi_nhap(conn, MOI_NHAP_NGAY)

    def ten_hang(self, codes: list[str]) -> dict[str, str]:
        """Tên trong app của các mã còn dùng (mã ngừng dùng hoặc hàng thử thì không có)."""
        if not codes:
            return {}
        if self._ket_noi_db:
            ra = {c: self._ket_noi_db(c) for c in codes}
            return {c: sp.name for c, sp in ra.items() if sp}
        from .du_lieu import ket_noi, lay_san_pham

        with ket_noi(self.ch.database_url) as conn:
            return {c: sp.name for c, sp in lay_san_pham(conn, codes).items()}

    def chon_ma_lich(self, so: int, bo_qua: set[str]) -> list[tuple[str, bool]]:
        """TUẤN 08/11 (Đợt 4): lấy trước Hàng mới nhập chưa có trên web đã có ảnh (mới nhất trước),
        còn chỗ thì lấy mã khác đã có ảnh mà chưa có trên web. Trả [(mã, là hàng mới nhập)]."""
        if so <= 0:
            return []
        co_anh = hd.ma_co_anh(self.goc)
        try:
            moi = [(c.upper(), t) for c, t in self.hang_moi_nhap() if c.upper() in co_anh and c.upper() not in bo_qua]
        except Exception as e:  # noqa: BLE001 — không đọc được hàng mới nhập thì vẫn soạn mã có ảnh như cũ
            in_(f"Lịch tự soạn: không đọc được hàng mới nhập ({e})")
            moi = []
        da_lay = {c for c, _ in moi}
        khac = sorted(c for c in co_anh if c not in bo_qua and c not in da_lay)
        ten = self.ten_hang(khac)
        hang = moi + [(c, ten[c]) for c in khac if c in ten]
        return [(c, c in da_lay) for c in hd.ma_chua_len_web(self.goc, hang)[:so]]

    def kiem_lich(self) -> int:
        lich = hd.doc_lich(self.goc)
        now = hd.bay_gio()
        if not lich.get("bat") or now.weekday() == 6 or lich.get("lan_cuoi") == now.date().isoformat():
            return 0
        if now.strftime("%H:%M") < str(lich.get("gio") or "07:00"):
            return 0
        hd.ghi_lich(self.goc, {"lan_cuoi": now.date().isoformat()})
        tt = hd.doc_trang_thai(self.goc)
        dang_co = {v.get("ma") for v in hd.ds(self.goc) if v.get("loai") == "san_pham" and v.get("trang_thai") not in hd.XONG}
        bo_qua = set(tt["nghi_trung"]) | dang_co
        cach = "codex" if hd.codex_song(self.goc) else ("tu_dong" if ten_ai(self.ch) else None)
        if cach is None:  # TUẤN 01/11: bỏ "Mẫu có sẵn"; không có Codex hay khóa API thì lịch không tự soạn
            in_("Lịch tự soạn: chưa có Codex hay khóa AI, bỏ qua hôm nay")
            return 0
        # TUẤN 08/11: bài viết chuyển sang app Dịch vụ SEO, lịch chỉ soạn sản phẩm. Máy chỉ soạn, anh duyệt mới đăng.
        so = 0
        for code, la_moi in self.chon_ma_lich(int(lich.get("so_sp") or 0), bo_qua):
            hd.tao_viec(self.goc, "san_pham", {"ma": code, "ten": code, "cach_viet": cach, "nguon": "lich", "hang_moi": la_moi})
            so += 1
        in_(f"Lịch tự soạn: tạo {so} việc")
        return so

    # ---------- vòng chạy ----------
    def nhip(self, dang_lam: str | None = None) -> None:
        hd.ghi_nhip(self.goc, {"ai": ten_ai(self.ch), "co_wp": self.co_wp, "dang_lam": dang_lam, "web": self.ch.wp_url})
        if time.monotonic() - getattr(self, "_kiem_codex", -1e9) > 60:  # mỗi phút một lần
            self._kiem_codex = time.monotonic()
            hd.chuyen_codex_qua_han(self.goc, bool(ten_ai(self.ch)))

    def lam_mot_viec(self) -> bool:
        try:
            with dang.khoa(self.ch.thu_muc):  # lệnh tay scripts/dang-web.sh đang chạy thì đợi
                v = hd.nhan_viec(self.goc)
                if not v:
                    return False
                buoc = "soan" if v["trang_thai"] == hd.DANG_SOAN else "dang"
                in_(f"{'Soạn' if buoc == 'soan' else 'Đăng'} {v['loai']} {v.get('ma') or v.get('chu_de') or v.get('ten', '')}")
                self.nhip(v["id"])
                may_dang = buoc == "dang" and v.get("duyet_boi") == hd.MAY_TU_DANG and not v.get("go")
                try:
                    self.soan(v) if buoc == "soan" else self.dang(v)
                except Exception as e:
                    in_(f"  LỖI: {e}")
                    traceback.print_exc()
                    self._cap_nhat(v, hd.LOI, loi=str(e)[:600], buoc_loi=buoc)
                    if may_dang and hd.ghi_loi_tu_dang(self.goc, str(e)):
                        in_("  Tự đăng lỗi liên tiếp: đã tự dừng tự đăng")
                else:
                    if may_dang:
                        hd.ghi_ok_tu_dang(self.goc)
                return True
        except RuntimeError as e:
            if "Đang có một lần chạy khác" in str(e):
                return False
            raise

    def chay(self, mot_lan: bool = False, nghi: float = 3.0) -> None:
        self.ch.tao_thu_muc()
        so = hd.phuc_hoi(self.goc)
        in_(f"Máy đăng web bắt đầu. AI: {ten_ai(self.ch) or 'chưa có khóa'}; web: {'có' if self.co_wp else 'CHƯA đặt WP_USER/WP_APP_PASSWORD'}"
            + (f"; phục hồi {so} việc dở" if so else ""))
        while True:
            self.nhip()
            try:
                if hd.lay_yeu_cau_lam_moi(self.goc) and self.co_wp:
                    self.lam_moi_web()
                for loai, web_id in hd.lay_yeu_cau_lam_moi_mot(self.goc):
                    try:
                        if self.co_wp:
                            self.lam_moi_mot(loai, web_id)
                    except Exception as e:
                        in_(f"  Không lấy lại được {loai} {web_id} từ web: {e}")
                    finally:
                        hd.xong_lam_moi_mot(self.goc, loai, web_id)
                self.kiem_lich()
                for viec_id in hd.den_han_tu_dang(self.goc):
                    in_(f"Tự đăng tới giờ: {viec_id}")
            except Exception as e:
                in_(f"  LỖI làm mới/lịch: {e}")
            co_viec = self.lam_mot_viec()
            if mot_lan:
                return
            if not co_viec:
                time.sleep(nghi)


def ly_do_khong_tu_dang(d: dict, files: list) -> str:
    """Lý do sản phẩm soạn xong không được tự đăng (phải chờ anh xem ở Đăng web). Trống: tự đăng được."""
    if not files:
        return "Chưa có ảnh sản phẩm."
    can = [str(x).strip() for x in d.get("can_kiem_tra") or [] if str(x).strip()]
    if can:
        return f"AI còn {len(can)} điểm chưa chắc: " + "; ".join(can)[:240]
    chu = f"{d.get('mo_ta_ngan_html', '')} {d.get('mo_ta_html', '')}"
    if re.search(r"\d[\d.,]*\s*(đ|vnđ|vnd|đồng|k)\b", chu, re.I) or re.search(r"bảo hành\s*\d+\s*(tháng|năm)", chu, re.I):
        return "Bài có nhắc giá hoặc số tháng bảo hành (tự đăng không được ghi)."
    return ""
