# Giai đoạn 5: dock CAN Send — kế hoạch triển khai

> **Cho người thực thi:** BẮT BUỘC dùng kỹ năng superpowers:executing-plans (Chi đã chọn "Tự làm, review cuối"). Các bước dùng checkbox `- [ ]`.

**Goal:** Người dùng gửi được frame CAN từ app — một lần bằng nút *Send* hoặc theo chu kỳ — sửa data trực tiếp hoặc sửa từng signal theo DBC, và các dòng gửi đó được lưu trong file `.bmcfg` theo từng network.

**Architecture:** Logic nằm ở `bm_app/can_send.py` (`CanSendTable`, không phụ thuộc Qt): giữ danh sách `CanSendRow` của một network, gắn vào `CyclicSender` của `NetworkRuntime`, và encode/decode signal qua `MergedDatabase` của network đó. `bm_gui/can_send_dock.py` chỉ là lớp hiển thị mỏng trên nó, theo đúng khuôn của Responder dock (ô chọn network ở đầu, bảng chính, bảng signal bên dưới). Tầng database được thêm `encode` để chiều ngược lại (signal → data) dùng chung một đường với `decode`.

**Tech Stack:** Python 3.12+, PySide6-Essentials, cantools 46 (encode DBC), python-can 4.6.1, pytest.

**Spec:** `https://claude.ai/artifact/DobKFNJofAq1Y8eM416hE3` (CTX-01…08, CAN-03, CAN-04, CFG-02, MEA-03) và thiết kế `docs/superpowers/specs/2026-12-15-multi-network-design.md` §5.9.

## Ràng buộc chung

- Mọi chữ trên giao diện bằng **tiếng Anh**; comment, tài liệu, commit message theo lệ hiện có của repo (code và commit bằng tiếng Anh, tài liệu trong `docs/` tiếng Việt).
- Kiến trúc tầng (import-linter, 5 hợp đồng): `bm_gui → bm_app → bm_hw → bm_core`. `bm_app` không import Qt; `bm_core` không import Qt, ctypes hay `can`. `cantools` chỉ được import trong `bm_core/db/dbc.py`.
- Lệnh test: `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -q -m "not hil"`. Lệnh lint: `uv run --no-sync ruff format . ; uv run --no-sync ruff check --fix . ; uv run --no-sync mypy ; uv run --no-sync lint-imports`.
- Chu kỳ hợp lệ: `MIN_PERIOD_MS = 1` … `MAX_PERIOD_MS = 10_000` (đã có trong `bm_core/can/cyclic.py`); `cycle_ms == 0` nghĩa là chỉ gửi khi bấm *Send*.
- Độ dài CAN FD hợp lệ: `CAN_FD_LENGTHS` trong `bm_core/types.py` (0–8, 12, 16, 20, 24, 32, 48, 64).
- Không làm counter, CRC, E2E tự động (ngoài phạm vi, theo thiết kế §5.9).
- Một PR cho cả giai đoạn, nhánh `claude/project-thread-kkxgi1`, mỗi task một commit.

## Review Focus

Năm lớp đầu vào spec ngụ ý nhưng test của các task không chạm tới, xếp theo mức dễ gây khó chịu nhất cho người dùng:

1. Dòng đang gửi theo chu kỳ bị **xóa** khi đang chạy: handle phải được `cyclic.remove` trước khi bỏ khỏi danh sách, nếu không frame vẫn bay ra bus mà bảng không còn dòng nào. (Test ở task 5.2.)
2. Người dùng đổi `cycle_ms` của một dòng đang bật từ 10 ms sang 0: dòng phải tự tắt và handle bị gỡ, chứ không giữ chu kỳ cũ. (Test ở task 5.2.)
3. `Stop` rồi `Start` lại: `CyclicSender.stop_all` tắt mọi dòng trong sender, nên nếu không gắn lại từ bảng thì sau Start không dòng nào gửi dù ô tích vẫn còn. (Test ở task 5.2 và 5.5.)
4. Network đổi database (Reload trong Network setup) trong khi bảng đang có dòng theo tên frame: tên không còn trong DBC mới thì dòng vẫn phải gửi được theo ID đã lưu, chỉ mất phần signal. (Test ở task 5.2.)
5. Dòng FD trên network không bật FD, hoặc network listen-only: `send` ném `SendRejected`, dock phải hiện lý do bằng chữ chứ không được làm hỏng network. (Test ở task 5.3.)

---

## Cấu trúc file

| File | Trách nhiệm |
| --- | --- |
| `src/bm_core/db/base.py` | thêm `encode` vào protocol `SignalDatabase` |
| `src/bm_core/db/dbc.py` | `DbcDatabase.encode` qua cantools |
| `src/bm_core/db/ldf_db.py` | `LdfDatabase.encode` qua `bm_core.codec.encode` |
| `src/bm_core/db/merge.py` | `MergedDatabase.encode` chuyển cho file sở hữu frame |
| `src/bm_app/can_send.py` | **mới** — `CanSendTable`, `SendRowError`: danh sách dòng gửi của một network, gắn vào `CyclicSender`, encode/decode signal |
| `src/bm_gui/can_send_dock.py` | **mới** — dock: ô chọn network CAN, bảng dòng gửi, nút Send, bảng signal |
| `src/bm_gui/main_window.py` | thêm dock vào bố cục, nối `measurement_changed`, gom `can_send` khi lưu |
| `src/bm_app/workspace.py` | `capture` nhận thêm `can_send` |
| `src/bm_gui/network_setup.py` | nút *Send frames* trong cây cho network CAN |
| `docs/vn1611-thu-nghiem.md` | mục "Giai đoạn 5": các bước AT-02, AT-03 |

---

## Task 5.1: `encode` trong tầng database

**Files:**
- Modify: `src/bm_core/db/base.py`, `src/bm_core/db/dbc.py`, `src/bm_core/db/ldf_db.py`, `src/bm_core/db/merge.py`
- Test: `tests/core/test_db_dbc.py`, `tests/core/test_db_ldf.py`, `tests/core/test_db_merge.py`

**Interfaces:**
- Consumes: `FrameKey`, `FrameInfo`, `DecodedSignal`, `bm_core.codec.encode`, `Value` (`int | float | str | bytes`).
- Produces:
  ```python
  # bm_core/db/base.py, trong protocol SignalDatabase
  def encode(self, key: FrameKey, values: Mapping[str, Value], base: bytes | None = None) -> bytes: ...
  ```
  Hợp đồng chung cho cả ba lớp cài đặt:
  - trả về payload đúng `FrameInfo.length` của frame;
  - signal không có trong `values` giữ nguyên giá trị lấy từ `base`; `base is None` nghĩa là `bytes(length)`;
  - `values` nhận giá trị vật lý (số) hoặc tên giá trị logic (chuỗi, ví dụ `"Open"`);
  - `KeyError` khi `key` không có trong database, hoặc tên signal không thuộc frame (thông điệp có tên frame);
  - `ValueError` khi giá trị không encode được (ngoài dải, sai kiểu), thông điệp lấy từ thư viện bên dưới.

- [ ] **Bước 1: Viết test hỏng**
  - `tests/core/test_db_dbc.py`:
    - `test_encode_sets_one_signal_and_keeps_the_rest`: `db.encode(FrameKey(416), {"Speed": 100.0})` rồi `encode(FrameKey(416), {"Temp": 20.0}, base=...)`; decode lại cho `Speed == 100.0` và `Temp == 20.0`, độ dài 8 byte.
    - `test_encode_accepts_a_logical_value`: `{"DoorState": "Open"}` cho signal `DoorState` có `raw == 1`.
    - `test_encode_rejects_an_unknown_signal`: `{"Nope": 1}` ném `KeyError` có chữ `"BodyStatus"`.
    - `test_encode_rejects_an_out_of_range_value`: `{"Speed": 1e6}` ném `ValueError`.
    - `test_encode_fd_frame_keeps_its_length`: `FrameKey(768)` với `{"Big": 5}` trả về đúng 64 byte.
    - `test_encode_unknown_frame_raises`: `FrameKey(0x7FE)` ném `KeyError`.
  - `tests/core/test_db_ldf.py`: `test_encode_lin_frame_updates_one_signal`: trên LDF mẫu, đổi một signal của một frame và decode lại thấy đúng, các signal khác giữ nguyên.
  - `tests/core/test_db_merge.py`: `test_encode_goes_to_the_file_that_owns_the_frame`: hai DBC, frame chỉ có ở file thứ hai; `MergedDatabase.encode` vẫn ra payload đúng. Và `test_encode_unknown_frame_raises_key_error`.
- [ ] **Bước 2:** Chạy `uv run --no-sync pytest tests/core/test_db_dbc.py tests/core/test_db_ldf.py tests/core/test_db_merge.py -q`. Kỳ vọng FAIL (`AttributeError: 'DbcDatabase' object has no attribute 'encode'`).
- [ ] **Bước 3: Cài đặt**
  - `DbcDatabase.encode`: lấy `msg = self._messages[key]` (không có thì `KeyError`); `base = base if base is not None else bytes(msg.length)`; `current = msg.decode(base, decode_choices=False, scaling=True, allow_truncated=True, allow_excess=True)`; kiểm tra mọi tên trong `values` nằm trong `current` (không thì `KeyError` kèm `msg.name`); `merged = {**current, **values}`; `data = msg.encode(merged, scaling=True, padding=True, strict=True)`; lỗi của cantools gói lại thành `ValueError(str(exc))`. Frame đa hợp (multiplex) chỉ sửa được signal của giá trị multiplexer hiện tại — đó chính là hệ quả của phép kiểm tra trên.
  - `LdfDatabase.encode`: tra `FrameDef` theo `key.frame_id`, gọi `bm_core.codec.encode(frame, values, base)`; `KeyError` của codec giữ nguyên.
  - `MergedDatabase.encode`: tra phần (part) sở hữu `key` giống `decode`, rồi chuyển lời gọi; không có thì `KeyError`.
  - Thêm `encode` vào protocol `SignalDatabase`.
- [ ] **Bước 4:** Chạy lại lệnh ở bước 2. Kỳ vọng PASS.
- [ ] **Bước 5: Commit** `git commit -m "Add encode to the signal databases"`.

---

## Task 5.2: `CanSendTable`

**Files:**
- Create: `src/bm_app/can_send.py`
- Test: `tests/app/test_can_send.py`

**Interfaces:**
- Consumes: `CanSendRow` (`bm_core.config`), `CanTx`, `SendRejected`, `CyclicSender` (`bm_core.can`), `NetworkRuntime`, `NetworkState` (`bm_app.measurement`), `FrameInfo`, `FrameKey`, `DecodedSignal`, `SignalDatabase.encode` (task 5.1), `CAN_FD_LENGTHS`.
- Produces:
  ```python
  class SendRowError(ValueError): ...   # dòng không hợp lệ; thông điệp tiếng Anh để hiện trên dock

  class CanSendTable:
      def __init__(self, rows: Iterable[CanSendRow] = ()) -> None
      @property
      def rows(self) -> tuple[CanSendRow, ...]
      def bind(self, runtime: NetworkRuntime | None) -> None
      def add(self, row: CanSendRow | None = None) -> int          # trả về chỉ số dòng mới
      def remove(self, index: int) -> None
      def replace(self, index: int, row: CanSendRow) -> None
      def set_enabled(self, index: int, on: bool) -> None
      def send_once(self, index: int) -> None
      def tx(self, index: int) -> CanTx
      def frame(self, index: int) -> FrameInfo | None
      def frame_names(self) -> list[str]
      def apply_frame_name(self, index: int, name: str) -> None
      def signals(self, index: int) -> list[DecodedSignal]
      def set_signal(self, index: int, name: str, value: int | float | str | bytes) -> None
      def sync_from_sender(self) -> bool                           # True khi có dòng vừa bị sender tắt
      def config_rows(self) -> tuple[CanSendRow, ...]
      def errors(self) -> dict[int, str]
  ```
  Quy tắc:
  - `bind(runtime)`: gỡ mọi handle cũ (kể cả khi runtime trước đã đóng), nhớ runtime mới, rồi thêm lại mọi dòng có `cycle_ms > 0` vào `runtime.cyclic` với `enabled` đúng như đang lưu. `bind(None)` chỉ gỡ. Gọi lại được nhiều lần (mỗi lần `prepare`/`Start` dựng runtime mới).
  - `replace`: kiểm tra hợp lệ bằng cách dựng `CanTx` (ném `SendRowError` kèm thông điệp của `ValueError`), kiểm tra `0 <= cycle_ms <= MAX_PERIOD_MS` và `cycle_ms == 0 or cycle_ms >= MIN_PERIOD_MS`; ép `enabled=False` khi `cycle_ms == 0`; nếu dòng đang có handle thì `cyclic.update(handle, tx)` để lần gửi kế tiếp dùng data mới mà không dời lưới chu kỳ (CTX-06); nếu `cycle_ms` đổi từ/khác 0 thì gỡ handle cũ và thêm lại theo chu kỳ mới.
  - `send_once`: `runtime.send(tx)`; `SendRejected` và `BusError` được bắt, ghi vào `errors()[index]` và **không** ném tiếp (network vẫn chạy); runtime là `None` hoặc không RUNNING thì ném `SendRowError("start the measurement first")`.
  - `apply_frame_name(index, name)`: lấy `FrameInfo` theo tên trong `runtime.database.frames()`; đặt `can_id`, `extended`, `fd` theo frame và cắt/đệm `data` về đúng `length` (CTX-07). Tên rỗng để nguyên ID đang nhập tay.
  - `signals`/`set_signal`: `frame()` là `None` (không DBC, hoặc tên không còn trong database mới) thì `signals()` trả rỗng và `set_signal` ném `SendRowError`; ngược lại `set_signal` gọi `database.encode(key, {name: value}, base=row.data)` rồi `replace` dòng với data mới.
  - `sync_from_sender`: đọc `cyclic.enabled(handle)` cho từng handle; dòng nào sender đã tắt (gửi lỗi) thì cập nhật `enabled=False` trong bảng và trả về `True`.
  - `config_rows`: đúng thứ tự bảng, dùng để ghi vào `MeasurementConfig.can_send` (CTX-08).

- [ ] **Bước 1: Viết test hỏng** (`tests/app/test_can_send.py`, dùng network CAN trên backend `simulated`/virtual như `can_net` trong `tests/app/test_measurement.py`, kênh duy nhất theo `uuid4`)
  - `test_bind_adds_only_cyclic_rows`: hai dòng, một `cycle_ms=0`, một `cycle_ms=10`; sau `bind` thì `runtime.cyclic.handles()` có đúng một phần tử.
  - `test_enable_sends_on_the_bus`: measurement `start`, bật dòng 10 ms, thu `drain` tới khi thấy `CanEvent` đúng ID với `Direction.TX`, trong 3 giây.
  - `test_change_data_while_cyclic_keeps_the_handle` (CTX-06): `replace` đổi `data`; `handles()` không đổi, và frame nhận được sau đó mang data mới.
  - `test_remove_stops_the_cyclic_row` (Review Focus 1): xóa dòng đang bật, `handles()` rỗng và sau 100 ms không còn frame mới của ID đó.
  - `test_cycle_zero_switches_the_row_off` (Review Focus 2): dòng 10 ms đang bật, `replace` với `cycle_ms=0` → `rows[0].enabled is False`, `handles()` rỗng.
  - `test_rebind_after_stop_restores_enabled_rows` (Review Focus 3): bật dòng, `measurement.stop()` (sender tắt mọi dòng), `measurement.start()` + `bind(runtime)` → dòng lại gửi.
  - `test_frame_name_fills_id_and_length`: DBC `samples/demo_body.dbc`, `apply_frame_name(0, "BodyStatus")` → `can_id == 416`, `extended is False`, `len(data) == 8`.
  - `test_signal_edit_updates_data`: `set_signal(0, "Speed", 100.0)` → decode lại data cho `Speed == 100.0`.
  - `test_unknown_frame_name_keeps_sending_by_id` (Review Focus 4): dòng có `name="Gone"` không có trong database → `frame()` là `None`, `signals()` rỗng, `send_once` vẫn gửi được.
  - `test_send_once_without_running_raises`: chưa `start` → `SendRowError`.
  - `test_listen_only_send_is_reported_not_raised` (Review Focus 5): network `listen_only=True`, `send_once` không ném, `errors()[0]` có chữ `"listen-only"`.
  - `test_invalid_row_is_rejected`: `CanSendRow(can_id=0x800)` (11-bit) → `SendRowError`.
  - `test_config_rows_round_trip`: `CanSendTable(rows).config_rows() == rows`.
- [ ] **Bước 2:** Chạy `uv run --no-sync pytest tests/app/test_can_send.py -q`. Kỳ vọng FAIL (`ModuleNotFoundError: bm_app.can_send`).
- [ ] **Bước 3: Cài đặt** `src/bm_app/can_send.py` theo hợp đồng ở trên. Trạng thái mỗi dòng giữ trong một `list[_RowState]` (`row: CanSendRow`, `handle: int | None`, `error: str`); chỉ số dòng là vị trí trong danh sách.
- [ ] **Bước 4:** Chạy lại lệnh ở bước 2. Kỳ vọng PASS.
- [ ] **Bước 5: Commit** `git commit -m "Add CanSendTable: rows, cyclic binding and signal encoding"`.

---

## Task 5.3: Dock CAN Send

**Files:**
- Create: `src/bm_gui/can_send_dock.py`
- Test: `tests/gui/test_can_send_dock.py`

**Interfaces:**
- Consumes: `CanSendTable`, `SendRowError` (5.2); `NetworkPicker` (`bm_gui.network_picker`); `Measurement`, `NetworkRuntime`, `NetworkState`; `CanSendRow`; `parse_hex_bytes`, `parse_value` (`bm_gui.responder_dock`).
- Produces:
  ```python
  class CanSendDock(QWidget):
      def __init__(self, parent: QWidget | None = None) -> None
      def set_config(self, can_send: Mapping[int, tuple[CanSendRow, ...]]) -> None   # khi Open / Network setup
      def config_rows(self) -> dict[int, tuple[CanSendRow, ...]]                     # khi Save
      def set_measurement(self, measurement: Measurement | None) -> None
      def refresh(self) -> None
      def add_row(self) -> None
      def remove_selected(self) -> None
      def send_selected(self) -> None
      picker: NetworkPicker
      table: QTableWidget      # cột: Send, On, Name, ID, Ext, FD, BRS, Len, Data, Cycle (ms)
      signals_table: QTableWidget   # cột: Signal, Value (edit), Raw
      hint: QLabel
  ```
  Quy tắc hiển thị:
  - `picker = NetworkPicker(frozenset({BusKind.CAN}), "No CAN network. Add one in Network setup…")`.
  - Mỗi network CAN có một `CanSendTable` riêng, giữ trong `dict[int, CanSendTable]`; `set_measurement` gọi `bind` cho network đang chọn và `bind` cho mọi network khác để chu kỳ của chúng vẫn chạy khi người dùng xem network khác.
  - Network `listen_only` → tắt toàn bộ bảng và nút, `hint` ghi `"Listen only: this network never sends. Turn it off in Network setup…"` (CAN-04).
  - Measurement không RUNNING → cột *Send* tắt, `hint` ghi `"Start the measurement to send frames (F9)."`; bảng vẫn sửa được (dock sửa được khi đang dừng, theo quyết định giai đoạn 4).
  - Cột *FD*/*BRS* chỉ bật khi network có `params.fd`; *Len* và *Data* chỉ nhận độ dài hợp lệ, lỗi thì hiện trên `hint` và ô quay về giá trị cũ.
  - `SendRowError` và `errors()` hiện trên `hint`, màu đỏ, không bật hộp thoại.
  - `QTimer` `REFRESH_MS = 200` gọi `sync_from_sender`; `True` thì vẽ lại ô tích (dòng bị sender tắt vì lỗi gửi).

- [ ] **Bước 1: Viết test hỏng** (`tests/gui/test_can_send_dock.py`, thêm helper `can_network`/`can_measurement` vào `tests/gui/support.py`)
  - `test_picker_lists_only_can_networks`: cấu hình một LIN và một CAN → combo có đúng một mục, tên network CAN.
  - `test_add_row_and_edit_data`: `add_row`, gõ `"01 02 03"` vào ô Data → `config_rows()[nid][0].data == bytes((1, 2, 3))`.
  - `test_invalid_data_shows_hint_and_keeps_old_value`: gõ `"zz"` → `hint` khác rỗng, data giữ nguyên.
  - `test_send_disabled_while_stopped`: chưa Start → nút Send tắt, `hint` có chữ `"Start the measurement"`.
  - `test_listen_only_disables_the_dock` (Review Focus 5): network `listen_only=True` → `dock.table.isEnabled() is False`, `hint` có chữ `"Listen only"`.
  - `test_fd_columns_need_an_fd_network`: network không FD → ô FD không sửa được; network FD → sửa được và nhận data 64 byte.
  - `test_signals_table_shows_and_edits`: dòng theo `BodyStatus`, sửa ô `Value` của `Speed` thành `"100"` → data đổi, bảng signal hiện `100`.
  - `test_cyclic_row_switched_off_by_sender_is_shown`: giả `CanSendTable` tắt dòng (gọi `set_enabled` rồi tắt trực tiếp trong sender), `refresh` → ô tích bỏ.
  - `test_rows_are_kept_per_network`: hai network CAN, mỗi cái một dòng khác nhau; đổi qua lại trong combo thì bảng hiện đúng dòng của network đang chọn.
- [ ] **Bước 2:** Chạy `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest tests/gui/test_can_send_dock.py -q`. Kỳ vọng FAIL (`ModuleNotFoundError: bm_gui.can_send_dock`).
- [ ] **Bước 3: Cài đặt** dock theo khuôn `responder_dock.py`: cờ `_busy` chặn vòng lặp khi tự đổi ô, `_fail(message)` ghi vào `hint`.
- [ ] **Bước 4:** Chạy lại lệnh ở bước 2. Kỳ vọng PASS.
- [ ] **Bước 5: Commit** `git commit -m "Add the CAN Send dock"`.

---

## Task 5.4: Gắn dock vào cửa sổ chính và file cấu hình

**Files:**
- Modify: `src/bm_gui/main_window.py`, `src/bm_app/workspace.py`
- Test: `tests/gui/test_main_window.py`, `tests/app/test_workspace.py`

**Interfaces:**
- Consumes: `CanSendDock` (5.3).
- Produces:
  ```python
  # bm_app/workspace.py
  def capture(
      self,
      measurement: Measurement,
      can_send: Mapping[int, tuple[CanSendRow, ...]] | None = None,
  ) -> None    # can_send=None giữ nguyên phần can_send đang có
  # bm_gui/main_window.py
  self.can_send_dock: CanSendDock
  DOCK_TITLES = ("Trace", "Scheduler", "Responder", "CAN Send", "Signals && statistics")
  ```
  Quy tắc:
  - `MainWindow._capture()` gọi `self.workspace.capture(self._measurement, self.can_send_dock.config_rows())`.
  - `apply_config` gọi `self.can_send_dock.set_config(config.can_send)` trước khi phát `measurement_changed`, để `bind` chạy trên bảng đã đúng.
  - Dock mới nằm cùng vùng với *Responder* (tab bên cạnh nó), để bố cục cũ đã lưu trong `window_state` vẫn mở được.
  - Dòng gửi của một network bị xóa trong Network setup cũng bị bỏ khỏi `can_send` — `NetworkEditor.remove` đã làm việc này từ giai đoạn 4, chỉ cần dock đọc lại qua `set_config`.

- [ ] **Bước 1: Viết test hỏng**
  - `tests/app/test_workspace.py`: `test_capture_takes_can_send_rows`: `capture(measurement, {2: (CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),)})` → `workspace.config.can_send[2]` đúng và `dirty is True`; `test_capture_without_can_send_keeps_the_rows`: gọi `capture(measurement)` sau đó, `can_send` không đổi.
  - `tests/gui/test_main_window.py`: `test_can_send_dock_exists` (có trong `window.docks`, tiêu đề `"CAN Send"`); `test_save_writes_can_send_rows`: thêm một dòng qua dock rồi `save()` → đọc lại file `.bmcfg` thấy dòng đó; `test_open_fills_the_dock`: mở file có `can_send` → bảng của dock hiện đủ số dòng.
- [ ] **Bước 2:** Chạy `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest tests/app/test_workspace.py tests/gui/test_main_window.py -q`. Kỳ vọng FAIL.
- [ ] **Bước 3: Cài đặt.**
- [ ] **Bước 4:** Chạy lại lệnh ở bước 2. Kỳ vọng PASS.
- [ ] **Bước 5: Commit** `git commit -m "Wire the CAN Send dock into the window and the config file"`.

---

## Task 5.5: Nút *Send frames* trong cây Network setup

**Files:**
- Modify: `src/bm_gui/network_setup.py`, `src/bm_gui/main_window.py`
- Test: `tests/gui/test_network_setup.py`

**Interfaces:**
- Produces:
  ```python
  # bm_gui/network_setup.py
  class NetworkSetupDialog:
      open_can_send = Signal(int)     # network id; cửa sổ chính mở dock và chọn network đó
  ```
  Quy tắc: mỗi network CAN có thêm một nút *Send frames…* trên trang thuộc tính của nó (tương đương Interactive Generator của CANoe, theo hình Chi gửi); bấm vào thì đóng hộp thoại và cửa sổ chính hiện `CAN Send` với network đó đang chọn. Không thêm nhánh con trong cây: các dòng gửi sửa trong dock chứ không sửa trong hộp thoại, nên một nhánh chỉ để xem sẽ dễ lệch với dock.

- [ ] **Bước 1: Viết test hỏng** (`tests/gui/test_network_setup.py`)
  - `test_can_network_has_a_send_frames_button`: chọn network CAN → nút hiện; chọn network LIN → nút ẩn.
  - `test_send_frames_button_emits_the_network_id`: bấm nút → nhận `open_can_send` với đúng id.
  - `tests/gui/test_main_window.py`: `test_open_can_send_selects_the_network`: phát tín hiệu → `can_send_dock.picker.combo.currentData() == nid` và dock đang hiện.
- [ ] **Bước 2:** Chạy `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest tests/gui/test_network_setup.py tests/gui/test_main_window.py -q`. Kỳ vọng FAIL.
- [ ] **Bước 3: Cài đặt.**
- [ ] **Bước 4:** Chạy lại lệnh ở bước 2. Kỳ vọng PASS.
- [ ] **Bước 5: Commit** `git commit -m "Open the CAN Send dock from Network setup"`.

---

## Task 5.6: Dọn các mục nhỏ còn lại của giai đoạn 4

**Files:**
- Modify: `src/bm_app/measurement.py`, `src/bm_gui/main_window.py`, `src/bm_gui/trace_dock.py` (hoặc nơi đặt `objectName` của Trace thêm)
- Test: `tests/app/test_measurement.py`, `tests/gui/test_trace_windows.py`

Ba mục rẻ nhất trong danh sách hoãn của giai đoạn 4; các mục còn lại (đổi tên network khi đang chạy không làm mới nhãn, `set_active` không kiểm tra trùng channel, schedule đã lưu không tự chạy) vẫn hoãn.

- [ ] **Bước 1: Viết test hỏng**
  - `test_prepare_keeps_the_old_config_when_validation_fails`: `prepare` với cấu hình hỏng (hai network cùng channel) ném lỗi nhưng `measurement.config` vẫn là cấu hình cũ.
  - `test_extra_trace_object_names_are_unique`: mở hai Trace thêm cùng tên → `objectName` khác nhau.
  - Rà và sửa chữ còn sót `"Not connected"` / `"connect again"` trong giao diện: `test_no_connect_wording_left`: grep trong `src/bm_gui` không còn hai chuỗi đó (test đọc file, dùng `Path.rglob`).
- [ ] **Bước 2:** Chạy `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest tests/app/test_measurement.py tests/gui/test_trace_windows.py -q`. Kỳ vọng FAIL.
- [ ] **Bước 3: Cài đặt:** `prepare` kiểm tra hợp lệ trước khi gán `self._config`; `objectName` của Trace thêm nối thêm số thứ tự khi trùng; đổi các chữ còn sót sang từ vựng Start/Stop.
- [ ] **Bước 4:** Chạy lại lệnh ở bước 2. Kỳ vọng PASS.
- [ ] **Bước 5: Commit** `git commit -m "Phase 4 leftovers: validate before assigning config, unique Trace names, Start/Stop wording"`.

---

## Task 5.7: Tài liệu thử nghiệm phần cứng

**Files:**
- Modify: `docs/vn1611-thu-nghiem.md`

- [ ] **Bước 1:** Thêm mục "Giai đoạn 5" với các bước Chi chạy trên bàn thử (VN1610 CAN 1 nối VN1611 CAN):
  - **AT-02**: hai network CAN 500 kbit/s, gắn `samples/demo_body.dbc`; thêm một dòng `BodyStatus` chu kỳ 10 ms trên network A; Start. Kỳ vọng: Trace của A hiện `Tx`, của B hiện `Rx`, cùng tên frame và signal đã decode; `Signals & statistics` của B đếm đúng khoảng 100 frame/giây.
  - **AT-03**: cùng bàn thử với CAN FD 500k/2M, dòng `FdFrame` 64 byte có BRS. Kỳ vọng: data 64 byte đúng, cột FD và BRS hiện đúng ở cả hai phía.
  - Thêm bước "sửa data khi đang chạy": đổi một byte trong ô Data của dòng đang gửi 10 ms, bên nhận thấy giá trị mới ở lần gửi kế tiếp, không có khoảng dừng.
  - Ghi rõ cách chạy không cần giao diện khi muốn: `tools/run_config.py <file.bmcfg>` (đã gửi được dòng `can_send` từ giai đoạn 3).
- [ ] **Bước 2: Commit** `git commit -m "Phase 5 hardware test steps (AT-02, AT-03)"`.

---

## Kiểm tra cuối giai đoạn

- [ ] `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -q -m "not hil"` — kỳ vọng: toàn bộ PASS, số test tăng so với 543 của giai đoạn 4.
- [ ] `uv run --no-sync ruff format . ; uv run --no-sync ruff check --fix . ; uv run --no-sync mypy ; uv run --no-sync lint-imports` — kỳ vọng: không lỗi, 5 hợp đồng import giữ nguyên.
- [ ] Chạy thử offscreen: một cấu hình hai network CAN trên backend virtual cùng kênh, thêm một dòng chu kỳ 10 ms, Start 2 giây, kiểm tra Trace bên nhận có frame, Stop, Save, mở lại và thấy dòng gửi còn nguyên. Kỳ vọng: không exception, dòng gửi đọc lại đúng.
- [ ] Chụp màn hình dock mới vào `/mnt/project-files/bus-monitor-phase5/` để gửi Chi.
