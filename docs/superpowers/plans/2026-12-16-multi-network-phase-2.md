# Bus Monitor nhiều network, giai đoạn 2: database DBC và decode theo network

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Mục tiêu:** Mỗi network decode bằng database của chính nó: DBC (cantools) cho CAN, LDF cho LIN, nhiều file trên một network được gộp và có cảnh báo khi trùng ID.

**Kiến trúc:** Package mới `bm_core/db` có giao thức `SignalDatabase` dùng chung cho LDF và DBC. Database tra frame theo `FrameKey(frame_id, extended)`, nên decode được cả hàng trace, event và hàng Fixed. `MergedDatabase` gộp các file của một network theo thứ tự, file đứng trước thắng. `NetworkRuntime` giữ một `MergedDatabase`. Trace và Signals decode mỗi hàng bằng database của network ghi trong hàng đó, không còn dùng "LDF đầu tiên" cho mọi network.

**Tech stack:** Python 3.12, cantools 46.0.0 (kéo theo python-can 4.6.1, textparser, crccheck, argparse_addons, wrapt), ldfparser, pytest.

**Spec:**
- Design §5.4: `docs/superpowers/specs/2026-12-15-multi-network-design.md`
- Đặc tả: https://claude.ai/artifact/DobKFNJofAq1Y8eM416hE3, các mục DB-01..07, TR-15, TR-17, NFR-20, NFR-21, AT-08
- Lộ trình: `docs/superpowers/plans/2026-12-15-multi-network.md`, dòng "2. Database"

## Ràng buộc chung

- Giữ mọi ràng buộc chung của kế hoạch tổng. Đặc biệt: một PR từ `main` mới nhất, mỗi task một commit; chữ giao diện tiếng Anh; lint bằng `ruff check`, `ruff format --check`, `mypy`, `lint-imports`.
- Baseline: 394 test pass (2026-12-16). Không test cũ nào được hỏng.
- Chỉ `bm_core.db.dbc` được import `cantools`. Không module nào trong `bm_core` import `can`. Thêm contract import-linter cho điều này.
- cantools 46 import `can` (python-can) khi được import. Vì vậy python-can trở thành phụ thuộc ngay từ giai đoạn 2, qua cantools. Đây là phụ thuộc gián tiếp, không vi phạm ràng buộc trên vì code của mình không import `can`.
- Decode chỉ làm lúc hiển thị, không lưu giá trị signal vào Trace (DB-07).
- Phải nạp DBC 2000 signal dưới 2 giây (NFR-20). Đo trên máy dev được 0,1 giây.

## Điểm cần review kỹ

1. **Data ngắn hơn độ dài message trong DBC** (DLC sai, frame bị cắt). Decode những signal nằm trọn trong data, bỏ qua phần còn lại, không ném lỗi. Test ở Task 2.2: `test_short_data_decodes_signals_that_fit`.
2. **Message multiplex có giá trị mux không định nghĩa.** Chỉ hiện signal mux, không ném lỗi. Test ở Task 2.2: `test_unknown_multiplexer_value_shows_only_the_multiplexer`.
3. **Một file trong danh sách lỗi cú pháp.** Các file khác vẫn decode được. Lỗi ghi tên file và số dòng. Test ở Task 2.3: `test_broken_file_reported_others_still_decode`.
4. **Reload khi đang chạy.** Database mới có hiệu lực mà không dừng bus. Nếu reload lỗi thì giữ database cũ và báo lỗi. Test ở Task 2.4: `test_reload_failure_keeps_old_database`.
5. **Hai network có cùng frame ID nhưng khác DBC.** Mỗi hàng Trace decode theo database của network của hàng đó. Test ở Task 2.5: `test_rows_decode_with_their_own_network_database`.

---

### Task 2.1: Giao thức `SignalDatabase` và `LdfDatabase`

**Files:**
- Create: `src/bm_core/db/__init__.py`, `src/bm_core/db/base.py`, `src/bm_core/db/ldf_db.py`
- Test: `tests/core/test_db_ldf.py`

**Interfaces:**
- Consumes: `LdfModel`, `codec.decode`, `codec.DecodedSignal`, `BusKind`, `BusEvent`, `trace_store.Row`.
- Produces (re-export trong `bm_core.db`):
  - `class FrameKey(NamedTuple): frame_id: int; extended: bool = False`
  - `def key_of(item: BusEvent | Row) -> FrameKey | None`. Trả về `None` khi không có id.
  - `@dataclass(frozen=True, slots=True) class FrameInfo`, gồm các trường `key: FrameKey`, `name: str`, `length: int`, `sender: str`, `signals: tuple[str, ...]`, `fd: bool`, `source: str`.
  - `class IssueLevel(Enum)`, có hai giá trị `WARNING` và `ERROR`.
  - `@dataclass(frozen=True, slots=True) class DatabaseIssue`, gồm các trường `source: str`, `level: IssueLevel`, `message: str` và `line: int | None = None`. Có `__str__` cho chữ tiếng Anh, ví dụ `"body.dbc line 5: Invalid syntax …"`.
  - `class DatabaseLoadError(Exception)`, có thuộc tính `issue: DatabaseIssue`.
  - `class SignalDatabase(Protocol)`, gồm:
    - thuộc tính `source: str`, `kind: BusKind`, `issues: tuple[DatabaseIssue, ...]`;
    - các phương thức `frame(key: FrameKey) -> FrameInfo | None`, `decode(key: FrameKey, data: bytes) -> list[DecodedSignal]`, `frames() -> Iterable[FrameInfo]`.
  - `class LdfDatabase` với `__init__(model: LdfModel, source: str)` và `classmethod load(path: str) -> LdfDatabase`. Khi lỗi, `load` ném `DatabaseLoadError`, kèm dòng đầu tiên của `load_ldf().errors`. Phương thức `model` trả về `LdfModel`.

- [ ] **Step 1: Viết test**
  - `test_ldf_frame_info`: nạp `samples/demo_lin22.ldf`. Gọi `db.frame(FrameKey(0x30))`, kết quả có `.name` bằng tên frame trong LDF, `.length` bằng `len(frame)` và `"Light_Lux" in .signals`.
  - `test_ldf_decode_matches_codec`: `db.decode(FrameKey(0x30), bytes([5,0,0]))` phải bằng `codec.decode(model.frames[0x30], bytes([5,0,0]))`.
  - `test_ldf_unknown_or_extended_key`: `frame(FrameKey(0x3F))` trả `None`. `frame(FrameKey(0x30, True))` trả `None`. `decode` của id lạ trả `[]`.
  - `test_key_of_event_and_row`: với `LinEvent(frame_id=0x21)`, `key_of` trả `FrameKey(0x21)`. Với `CanEvent(can_id=0x18DAF110, extended=True)`, trả `FrameKey(0x18DAF110, True)`. Với `Row` lấy từ `TraceStore` của hai event đó, trả cùng kết quả. Với `LinEvent` không có `frame_id`, trả `None`.
  - `test_ldf_load_error_names_file`: gọi `LdfDatabase.load` trên một file `.ldf` rác trong `tmp_path`. Phải ném `DatabaseLoadError`, và `err.issue.source` là đường dẫn đó.
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL vì module chưa có.
- [ ] **Step 3:** Cài đặt. `LdfDatabase.issues` luôn là `()`.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add SignalDatabase protocol and LdfDatabase`.

### Task 2.2: `DbcDatabase` qua cantools, file DBC mẫu, phụ thuộc mới

**Files:**
- Create: `src/bm_core/db/dbc.py`, `samples/demo_body.dbc`
- Modify: `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `src/bm_core/db/__init__.py`
- Test: `tests/core/test_db_dbc.py`

**Interfaces:**
- Consumes: Task 2.1.
- Produces:
  - `class DbcDatabase` với `classmethod load(path: str) -> DbcDatabase`, `classmethod from_string(text: str, source: str = "<string>") -> DbcDatabase` (dùng cho test), và `kind = BusKind.CAN`.
  - Mọi lỗi của cantools, kể cả `OSError`, được đổi thành `DatabaseLoadError`. Lấy `line` từ chuỗi `"at line N"` trong thông báo nếu có.

**Nội dung `samples/demo_body.dbc`** (viết tay, giá trị tham chiếu ghi trong test):
- `0x1A0` `BodyStatus`, 8 byte, chuẩn 11-bit, sender `BCM`:
  - `Speed`: 0|16@1+, hệ số 0.01, đơn vị `km/h`;
  - `Temp`: 16|8@1-, hệ số 0.5, offset −40, đơn vị `degC`;
  - `DoorState`: 24|2@1+, value table `0 "Closed" 1 "Open" 2 "Ajar"`.
- `0x18DAF110` extended `DiagFrame`, 8 byte:
  - `Counter`: big-endian 7|8@0+.
- `0x200` `MuxFrame`, 8 byte:
  - `Mode M`: 0|8@1+;
  - `Low m0`: 8|8@1+;
  - `High m1`: 8|16@1+ hệ số 0.1.
- `0x300` `FdFrame`, CAN FD, 64 byte, có `BA_ "VFrameFormat" BO_ 768 14;`:
  - `Big`: 480|32@1+.

**Các bước:**

- [ ] **Step 1: Viết test** dùng `DbcDatabase.load("samples/demo_body.dbc")`.
  - `test_standard_frame_reference_values`:
    - Data `bytes([0x10,0x27,0x5A,0x01,0,0,0,0])` phải decode ra:
      - `Speed` có `physical == 100.0` và `unit == "km/h"`;
      - `Temp` có `physical == 5.0`;
      - `DoorState` có `logical == "Open"` và `raw == 1`.
    - `frame(FrameKey(0x1A0)).sender == "BCM"`.
  - `test_extended_id_is_a_different_key`:
    - `frame(FrameKey(0x18DAF110, True)).name == "DiagFrame"`;
    - `frame(FrameKey(0x18DAF110)) is None`;
    - big-endian: `decode(..., bytes([0xAB]+[0]*7))` ra `Counter.raw == 0xAB`.
  - `test_multiplexed_signals`:
    - Mode 0 với data `bytes([0,7,0,0,0,0,0,0])` ra tên `["Mode","Low"]` và `Low.raw == 7`;
    - Mode 1 với data `bytes([1,0x10,0x27,0,0,0,0,0])` ra `High.physical == 1000.0`.
  - `test_unknown_multiplexer_value_shows_only_the_multiplexer` (điểm review 2): Mode 9 chỉ ra `["Mode"]`.
  - `test_short_data_decodes_signals_that_fit` (điểm review 1): `0x1A0` với 2 byte chỉ ra `["Speed"]`, không ném lỗi.
  - `test_fd_frame`:
    - `frame(FrameKey(0x300)).fd is True` và `.length == 64`;
    - `decode` 64 byte có byte 60..63 = `01 00 00 00` ra `Big.raw == 1`.
  - `test_syntax_error_reports_file_and_line`: dùng file lỗi ở dòng 5 trong `tmp_path`. Phải ném `DatabaseLoadError` có `issue.line == 5` và `issue.source` là đường dẫn.
  - `test_load_2000_signals_under_2s` (NFR-20): sinh 250 message × 8 signal vào `tmp_path`, rồi assert `load` chạy dưới 2,0 giây.
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL.
- [ ] **Step 3: Thêm phụ thuộc**
  - Thêm `"cantools>=46,<47"` vào `[project] dependencies`.
  - Tạo lại `requirements.txt` và `requirements-dev.txt` bằng đúng lệnh ghi ở dòng đầu mỗi file. Kết quả phải có `cantools==46.0.0`, `python-can==4.6.1` và `wrapt`.
  - Thêm contract import-linter `"Only bm_core.db.dbc uses cantools; nobody in bm_core uses python-can"`. Đây là contract `forbidden`:
    - `source_modules`: mọi module `bm_core` trừ `bm_core.db.dbc`, liệt kê theo package;
    - `forbidden_modules = ["cantools", "can"]`.
    - Nếu import-linter không có `ignore_imports` phù hợp thì dùng hai contract: một cho `can` trên cả `bm_core`, một cho `cantools` trên `bm_core` với `ignore_imports = ["bm_core.db.dbc -> cantools"]`.
- [ ] **Step 4: Cài đặt `DbcDatabase`**
  - Nạp bằng `cantools.database.load_file(path, database_format="dbc", strict=False)`.
  - Tra message qua dict `FrameKey -> Message`, dựng một lần lúc nạp, khóa là `(msg.frame_id, msg.is_extended_frame)`.
  - Decode: gọi `msg.decode(data, decode_choices=False, scaling=True, allow_truncated=True, allow_excess=True)` để lấy giá trị vật lý, và gọi thêm một lần với `scaling=False` để lấy raw. `logical` lấy từ `signal.choices`.
  - Giá trị mux không có trong DBC làm cantools ném `DecodeError` ("expected multiplexer id 0 or 1, but got 9"; đã thử với cantools 46.0.0). Khi đó chỉ decode signal mux. Ví dụ: lúc nạp, dựng sẵn cho mỗi message có mux một `cantools.database.can.Message` phụ chỉ chứa các signal mux, rồi decode bằng message đó.
  - Bắt mọi lỗi decode khác của cantools và trả `[]`, vì frame lạ trên bus không được làm hỏng hiển thị.
- [ ] **Step 5:** Chạy toàn bộ test và lint, kỳ vọng pass.
- [ ] **Step 6:** Commit `Add DbcDatabase (cantools) with demo DBC; cantools joins the dependencies`.

### Task 2.3: `MergedDatabase` và nạp database của một network

**Files:**
- Create: `src/bm_core/db/merge.py`
- Test: `tests/core/test_db_merge.py`

**Interfaces:**
- Consumes: Task 2.1 và 2.2, `NetworkDef`.
- Produces:
  - `class MergedDatabase(SignalDatabase)` với `__init__(kind: BusKind, parts: Sequence[SignalDatabase], load_issues: Sequence[DatabaseIssue] = ())`.
    - `source` là các tên file nối bằng `", "`.
    - `issues` gồm lỗi nạp file rồi đến cảnh báo trùng.
    - `parts` giữ thứ tự.
    - `frame` và `decode` theo file đứng trước.
  - `def load_network_database(net: NetworkDef, *, preloaded: Mapping[str, SignalDatabase] | None = None) -> MergedDatabase`.
    - Nạp từng file theo `net.databases` bằng `LdfDatabase.load` hoặc `DbcDatabase.load`, chọn theo đuôi file.
    - File lỗi trở thành `DatabaseIssue(level=ERROR)`, các file khác vẫn được nạp (DB-05).
    - `preloaded` cho phép dùng lại `LdfDatabase` đã nạp cho scheduler, để không đọc LDF hai lần.
  - Chữ cảnh báo trùng có dạng: `"ID 0x1A0 is defined in body.dbc and body_ext.dbc; using body.dbc"`. ID extended có hậu tố `x`, giống TR-12. Tên file chỉ lấy phần basename.

**Các bước:**

- [ ] **Step 1: Viết test.** DBC nhỏ được viết bằng `DbcDatabase.from_string` hoặc ghi vào `tmp_path`.
  - `test_first_file_wins_and_duplicate_is_warned` (AT-08, DB-03): hai DBC cùng định nghĩa `0x1A0` với tên khác nhau.
    - `merged.frame(FrameKey(0x1A0)).name` là tên trong file đầu.
    - Có đúng một issue `WARNING`, chứa `"0x1A0"` và tên cả hai file.
  - `test_standard_and_extended_same_number_do_not_clash`: file A có `0x100` chuẩn, file B có `0x100` extended. Không có cảnh báo, cả hai key đều tra được.
  - `test_broken_file_reported_others_still_decode` (điểm review 3): danh sách gồm file tốt, file lỗi cú pháp, rồi file tốt.
    - `issues` có một `ERROR` với `line` khác `None` và tên file lỗi.
    - Frame của cả hai file tốt đều decode được.
  - `test_missing_file_is_an_error_issue`: đường dẫn không tồn tại sinh issue `ERROR` có tên file.
  - `test_order_decides_precedence` (DB-04): đảo thứ tự hai file trong `NetworkDef.databases` thì file thắng cũng đổi.
  - `test_preloaded_ldf_is_reused`: truyền `preloaded={path: ldf_db}`. Phần tử đầu của `merged.parts` phải là đúng object đó (so bằng `is`).
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Merge several databases per network with duplicate-ID warnings`.

### Task 2.4: Database trong `Measurement` và nạp lại

**Files:**
- Modify: `src/bm_app/measurement.py`
- Test: `tests/app/test_measurement.py`

**Interfaces:**
- Consumes: Task 2.3, `ConnectReport.warnings` (giai đoạn 1).
- Produces:
  - `NetworkRuntime.database: MergedDatabase`. Gán khi tạo; có thể thay bằng `set_database`. `NetworkRuntime.ldf` giữ nguyên, là model của LDF đầu tiên, dùng cho scheduler và responder (DB-06).
  - `NetworkRuntime.set_database(db: MergedDatabase) -> None`. Phép gán là atomic, an toàn khi thread GUI đọc.
  - `Measurement.databases() -> dict[int, SignalDatabase]`, theo network id, cho Trace và Signals.
  - `Measurement.reload_databases(network_id: int) -> list[DatabaseIssue]`:
    - Đọc lại file theo `config.network(id).databases`, nên thứ tự mới có hiệu lực.
    - Không dừng bus, chạy được ở mọi trạng thái (DB-04).
    - Nếu mọi file đều lỗi trong khi bản cũ có ít nhất một phần, thì giữ database cũ và trả về các issue.
  - `Measurement.set_network_databases(network_id: int, databases: tuple[str, ...]) -> list[DatabaseIssue]`: thay danh sách file trong `config` rồi reload. Phần GUI ở giai đoạn 4 sẽ dùng.
  - `connect()` đưa mọi `DatabaseIssue` cấp ERROR và WARNING vào `ConnectReport.warnings[id]`, nối bằng xuống dòng.

**Quyết định của Claude.** Với network LIN, nếu **LDF đầu tiên** lỗi thì network đó vẫn không connect được (`NetworkSetupError`, giống hiện nay). Lý do là scheduler và responder cần LDF đó. LDF thứ hai trở đi mà lỗi thì chỉ cảnh báo. Network CAN không bao giờ hỏng chỉ vì DBC lỗi.

**Các bước:**

- [ ] **Step 1: Viết test**
  - `test_runtime_database_merges_network_files`: network LIN có hai LDF giống nhau. `runtime.database.parts[0].model() is runtime.ldf`, và `report.warnings[1]` có cảnh báo trùng ID.
  - `test_broken_second_database_is_a_warning`: LDF tốt rồi `.ldf` rác. `report.failed == {}`, `"line" in report.warnings[1] or path in report.warnings[1]`, và network ở trạng thái CONNECTED.
  - `test_reload_picks_up_new_order_while_running`: đang RUNNING, đổi thứ tự file qua `set_network_databases`. Network vẫn RUNNING, và `databases()[id]` decode theo file mới đứng đầu.
  - `test_reload_failure_keeps_old_database` (điểm review 4): xóa file DBC rồi reload. Trả về issue ERROR, `databases()[id]` vẫn là object cũ, network vẫn RUNNING.
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. `_load_network_ldf` giữ vai trò nạp LDF đầu, rồi truyền `preloaded` vào `load_network_database`.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Measurement keeps a merged database per network; reload without disconnect`.

### Task 2.5: Trace và Signals decode theo database của network

**Files:**
- Modify: `src/bm_app/trace_presenter.py`, `src/bm_app/signal_monitor.py`, `src/bm_gui/trace_models.py`, `src/bm_gui/trace_dock.py`, `src/bm_gui/stats_dock.py`
- Test: `tests/app/test_trace_presenter.py`, `tests/app/test_signal_monitor.py`, `tests/gui/test_trace_dock.py`, `tests/gui/test_stats_dock.py`

**Interfaces:**
- Consumes: Task 2.4 `Measurement.databases()`, `NetworkRuntime.database`.
- Produces:
  - `DatabaseMap = Mapping[int, SignalDatabase]` trong `trace_presenter`.
  - Chữ ký mới:
    - `frame_name(db: SignalDatabase | None, key: FrameKey | None)`;
    - `decode_row(row: Row, databases: DatabaseMap)`;
    - `describe_row(row, databases)`;
    - `row_matcher(text, errors_only, databases)`;
    - `id_matcher(text, errors_only, db: SignalDatabase | None)`;
    - `decode_fixed(row, db)`.
  - `SignalMonitor(db: SignalDatabase | None)` với `set_database`. `update(events: Iterable[BusEvent])` chỉ nhận event của network mà dock đang xem. Lọc là việc của dock, như ở giai đoạn 1.
  - `ScrollModel.set_store(store, databases: DatabaseMap)`. `FixedModel` nhận `SignalDatabase | None`, là database của network LIN mà các dock đang xem, đến giai đoạn 4.
  - `row_matcher` khớp text theo tên frame và tên signal trong database của **network của hàng** (TR-15).

**Các bước:**

- [ ] **Step 1: Viết test**
  - `test_rows_decode_with_their_own_network_database` (điểm review 5): hai network LIN có LDF khác nhau. Dùng `samples/demo_lin22.ldf` và một bản sao trong `tmp_path` đổi tên signal của frame `0x30`. Hai hàng `0x30`, một ở network 1 và một ở network 2. `describe_row` của mỗi hàng phải có tên signal của LDF tương ứng.
  - `test_text_filter_uses_row_network_database`: lọc theo tên signal chỉ có trong LDF của network 2 thì chỉ khớp hàng của network 2.
  - `test_can_row_decodes_with_dbc`: hàng `CanEvent(0x1A0)` ở network 3 có `demo_body.dbc`. `decode_row` phải ra `Speed`, `Temp` và `DoorState`. Giao diện chưa hiện hàng CAN cho tới giai đoạn 4.
  - Sửa các test cũ đang truyền `ldf` sang truyền `{1: LdfDatabase(model, path)}`. Mọi khẳng định cũ phải giữ nguyên.
- [ ] **Step 2:** Chạy test, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. Bỏ `_first_ldf` trong `trace_dock` và thay bằng `measurement.databases()`. Stats dock dùng `runtime.database`.
- [ ] **Step 4:** Chạy toàn bộ test và lint, kỳ vọng pass.
- [ ] **Step 5:** Commit `Trace and signals decode each row with its own network database`.

### Task 2.6: Cài đặt offline và tài liệu

**Files:**
- Modify: `README.md`, `docs/vn1611-thu-nghiem.md`, các file `.bat` nếu cần

- [ ] Kiểm tra `download_packages.bat` lấy đủ wheel từ `requirements.txt` mới. Trên Linux, chạy `pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp -r requirements.txt -r requirements-build.txt -d /tmp/wheels`. Kỳ vọng: thành công và có wheel `wrapt` cho `win_amd64`.
- [ ] Ghi vào README và `docs/vn1611-thu-nghiem.md`: phải chạy lại `download_packages.bat` rồi `setup.bat`, vì có thêm cantools và python-can. Ghi thêm cách thử decode DBC bằng `samples/demo_body.dbc` khi đã có phần CAN (giai đoạn 3).
- [ ] Commit `docs: offline install needs the new wheels (cantools, python-can)`.

---

## Kiểm tra cuối giai đoạn

- `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -q -m "not hil"`. Kỳ vọng: mọi test pass, số test lớn hơn 394.
- Lint đầy đủ. Kỳ vọng: sạch, import-linter có 4 hoặc 5 contract đều KEPT.
- Cổng của lộ trình: DBC mẫu trong `samples/` decode khớp giá trị tham chiếu viết tay (Task 2.2). Hành vi LIN không đổi, nghĩa là mọi test LIN cũ vẫn pass.
