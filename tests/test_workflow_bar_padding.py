"""Điện thoại: thanh Bước tiếp cố định ở đáy không được che phần cuối trang (Đơn mua, phiếu kho)."""
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "app/web/static/app.css").read_text(encoding="utf-8")


def test_main_padding_follows_every_workflow_action_bar():
    # Trang Đơn mua và phiếu kho dùng class workflow-action không kèm data-workflow-action.
    assert "body:has(.workflow-action) main {padding-bottom:calc(40vh + 1rem);}" in CSS
    assert "body:has([data-workflow-action]) main" not in CSS
