# bus_monitor

Ứng dụng PC để monitor và điều khiển LIN bus (tương tự CANoe cho LIN) qua phần cứng Vector như VN1611.

Mã nguồn được phát triển theo từng giai đoạn; xem các pull request để theo dõi tiến độ.

## Cấu trúc

| Package | Vai trò |
| --- | --- |
| `lin_core` | Lõi thuần Python: kiểu dữ liệu, giao thức LIN, LDF, codec, scheduler. Không import Qt hay ctypes. |
| `lin_hw` | Các backend `LinBus`: mô phỏng, phát lại log, Vector XL (VN1611). |
| `lin_app` | Điều phối (`Session`, `EventDispatcher`), không phụ thuộc Qt. |
| `lin_gui` | Giao diện PySide6. |

Hướng phụ thuộc `lin_gui → lin_app → lin_hw → lin_core` được kiểm tra bằng import-linter.

`samples/demo_lin22.ldf` là LDF mẫu tự viết (giả định), dùng cho phát triển và test cho đến khi có LDF thật.

## Phát triển

Cần Python 3.12+ và [uv](https://docs.astral.sh/uv/).

```bash
uv venv
uv pip install -e ".[dev]"        # thêm ",gui" để cài PySide6
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest -m "not hil"        # test HIL cần VN1611 trên Windows
pre-commit install                # tuỳ chọn
```
