# bus_monitor

Ứng dụng PC để monitor và điều khiển LIN bus (tương tự CANoe cho LIN) qua phần cứng Vector như VN1611.

Mã nguồn được phát triển theo từng giai đoạn; xem các pull request để theo dõi tiến độ.

## Cấu trúc

| Package | Vai trò |
| --- | --- |
| `bm_core` | Lõi thuần Python: kiểu dữ liệu, giao thức LIN, LDF, codec, scheduler. Không import Qt hay ctypes. |
| `bm_hw` | Các backend `LinBus`: mô phỏng, phát lại log, Vector XL (VN1611). |
| `bm_app` | Điều phối (`Session`, `EventDispatcher`), không phụ thuộc Qt. |
| `bm_gui` | Giao diện PySide6. |

Hướng phụ thuộc `bm_gui → bm_app → bm_hw → bm_core` được kiểm tra bằng import-linter.

`samples/demo_lin22.ldf` là LDF mẫu tự viết (giả định), dùng cho phát triển và test cho đến khi có LDF thật.

## Cài đặt trên Windows (không cần internet)

Cần Python 3.12 (64-bit). Các file wheel nằm trong thư mục `packages\` (không đưa vào git vì lớn, khoảng 80 MB).

1. Trên máy có internet, chạy một lần `download_packages.bat` để tải wheel vào `packages\` (thêm `/dev` nếu cần cả công cụ phát triển).
2. Chép cả thư mục dự án, gồm `packages\`, sang máy đích rồi chạy `setup.bat`: script tạo `.venv`, cài thư viện từ wheel (`--no-index`) và cài chính dự án.
3. Chạy chương trình bằng `run.bat`.

**Khi cập nhật lên bản có giai đoạn 2 trở đi:** app cần thêm `cantools` và `python-can` (cùng `wrapt`, `crccheck`, `textparser`, `argparse_addons`). Chạy lại `download_packages.bat` trên máy có internet, chép `packages\` mới sang, rồi chạy `setup.bat` (dùng `/recreate` nếu cài lỗi).

`setup.bat` nhận `/dev` (cài thêm pytest, ruff, mypy...), `/recreate` (xóa `.venv` cũ) và `/nopause`. Phiên bản thư viện được ghim trong `requirements.txt`, `requirements-dev.txt` và `requirements-build.txt`; tạo lại bằng `uv pip compile` (lệnh nằm ở dòng đầu mỗi file) sau khi đổi `pyproject.toml`.

## Phát triển

Cần Python 3.12+ và [uv](https://docs.astral.sh/uv/).

```bash
uv venv
uv pip install -e ".[dev]"        # thêm ",gui" để cài PySide6 (bản Essentials, đủ cho giao diện)
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest -m "not hil"        # test HIL cần VN1611 trên Windows
pre-commit install                # tuỳ chọn
```
