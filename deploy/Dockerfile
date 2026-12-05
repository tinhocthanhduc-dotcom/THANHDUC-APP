FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Chromium chỉ để xuất PDF báo giá đúng mẫu in A4 (app/quote_pdf.py); fonts-dejavu đủ dấu tiếng Việt khi không tải được font Google.
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
ENV TD_PDF_BROWSER=/usr/bin/chromium
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
# Màn Đăng web dùng chung khuôn hàng việc với máy đăng web (chỉ thư viện chuẩn).
COPY dang_web ./dang_web
COPY alembic.ini .
RUN useradd --system --uid 1000 td && mkdir -p /app/data/files && chown -R td /app
USER td
# Mỗi lần khởi động: nâng cấp cấu trúc database rồi chạy API.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --proxy-headers"]
