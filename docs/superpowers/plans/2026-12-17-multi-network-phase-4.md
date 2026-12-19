# Bus Monitor nhiều network, giai đoạn 4: giao diện nhiều network

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Mục tiêu:** Người dùng tạo, sửa, lưu và mở một cấu hình gồm nhiều network CAN và LIN ngay trong app. Họ bấm Start/Stop như measurement của CANoe và xem mọi network trong Trace chung, Trace thêm, thanh trạng thái và các dock. Sau giai đoạn này không còn phải viết file `.bmcfg` bằng tay.

**Kiến trúc:**
- Logic sửa cấu hình nằm trong `bm_app` (không Qt):
  - `NetworkEditor` thêm, xóa, nhân bản, đổi tên network, gắn channel và kiểm tra lỗi.
  - `Workspace` giữ cấu hình đang mở, đường dẫn file, dấu "chưa lưu" và danh sách Recent.
- `bm_gui` chỉ hiển thị và gọi các lớp đó:
  - hộp thoại `NetworkSetupDialog`;
  - nhiều `TraceDock` dùng chung `TraceStore`;
  - ô chọn network trong các dock;
  - nhãn trạng thái cho từng network.
- Connect dialog và `bm_app/connection.py` bị bỏ. Network setup thay chỗ của chúng.
- **Measurement kiểu CANoe (Chi chọn 2026-12-17):** không còn nút Connect/Disconnect.
  - Mỗi network có trạng thái **Active/Inactive**, độc lập với nhau. Trường `NetworkDef.enabled` mang ý nghĩa này; trên giao diện ghi là `Active`.
  - **Start** mở và kích hoạt channel của mọi network Active. Network nào không mở được (ví dụ CANoe đang giữ) được báo trong bảng tổng hợp, các network khác vẫn chạy.
  - **Stop** dừng monitor, dừng schedule LIN và frame CAN chu kỳ, rồi **nhả mọi channel** (port và driver). Trace và bộ đếm vẫn giữ tới lần Start sau.
  - Giữa hai lần chạy, các dock vẫn sửa được (dòng Responder, schedule đã chọn…) và được áp dụng ở lần Start sau.
- Thứ tự Trace giữa các network giữ như hiện tại: mỗi lượt drain sắp theo thời gian rồi nối vào Trace, không giữ event lại (Chi đồng ý 2026-12-17). `Measurement.drain` vẫn là chỗ duy nhất quyết định thứ tự. Vì vậy sau này có thể thêm watermark mà không phải sửa GUI.

**Tech stack:** Python 3.12, PySide6-Essentials, pytest + `QT_QPA_PLATFORM=offscreen`. Không thêm phụ thuộc mới.

**Spec:**
- Design §5.1, §5.8, §5.10, §5.11: `docs/superpowers/specs/2026-12-15-multi-network-design.md`
- Đặc tả: https://claude.ai/artifact/DobKFNJofAq1Y8eM416hE3. Các mục NET-01..11, MEA-01, MEA-06, MEA-08, TR-11..20, GUI-01..03, CFG-01..07. Nghiệm thu: AT-01, AT-04, AT-08, AT-12.
- Lộ trình: dòng "4. GUI nhiều network" trong `docs/superpowers/plans/2026-12-15-multi-network.md`.

## Ràng buộc chung

- Giữ mọi ràng buộc của kế hoạch tổng. Mỗi task là một commit trong một PR tách từ `main`. Chữ trên giao diện và thông báo lỗi bằng tiếng Anh.
- Baseline: 493 test pass (2026-12-17, sau PR #21).
- `bm_app` không import Qt (contract import-linter đã có). Mọi quy tắc có thể test được mà không cần cửa sổ thì đặt trong `bm_app`.
- Quy tắc Q5 cũ (Stop giữ channel, Disconnect mới nhả) được thay bằng: Stop nhả mọi channel, kể cả khi một bước dừng bị lỗi (`atexit` vẫn đóng mọi bus khi app thoát).
- Sửa thông số bus (channel, loại, bitrate, role, Active) khi measurement đang chạy thì bị chặn và có thông báo. Thêm, bớt hay đổi thứ tự database thì luôn được phép (NET-11).
- Tên network không rỗng và không trùng, so sánh không phân biệt hoa thường (NET-04). Tên mặc định là `CAN1`, `CAN2`… và `LIN1`, `LIN2`… không trùng (NET-02).
- Một channel chỉ gắn một network (NET-05). `validate_networks` đã kiểm việc này, editor dùng lại.
- Màu network: một bảng 8 màu cố định theo thứ tự network. Network thứ 9 quay vòng về màu đầu.
- Phím tắt: F9 = Start, F10 và Esc = Stop (MEA-08, design §5.10).
- Mở app thì nạp lại cấu hình gần nhất nhưng **không** tự Start (CFG-06). Recent có tối đa 8 file.
- Lần đầu chạy, khi chưa có cấu hình nào, app tạo network `LIN1` từ Connect settings cũ trong `settings.json` (CFG-05). Hàm `network_from_connect_settings` đã có sẵn.

## Điểm cần review kỹ

1. **Sửa cấu hình khi measurement đang chạy.** Thông số bus của mọi network bị khóa và có dòng giải thích. Danh sách database vẫn sửa được và Reload chạy ngay trên network đang chạy. Bấm OK không được làm mất measurement đang chạy. Test ở Task 4.2: `test_bus_params_locked_while_running`. Test ở Task 4.3: `test_database_change_while_running_keeps_measurement`.
2. **Channel không còn tìm thấy hoặc đang bị app khác giữ.** Network vẫn giữ channel đó, hiện `(not found)` hoặc `In use`. Lưu file không làm mất channel. Test ở Task 4.1: `test_channel_choices_mark_used_in_use_and_missing`.
3. **Đóng app hoặc mở file khác khi có thay đổi chưa lưu.** App hỏi Save, Discard hoặc Cancel. Chọn Cancel thì mọi thứ giữ nguyên. Test ở Task 4.3: `test_unsaved_changes_prompt_and_cancel_keeps_state`.
4. **Trace thêm khi ring quay vòng và khi Clear.** Mỗi Trace có view riêng. Clear làm mọi Trace trống (TR-19, AT-12). Ring đầy không làm Trace nào reset. Test ở Task 4.5: `test_clear_empties_every_trace_window`.
5. **Fixed mode với CAN và LIN cùng ID.** CAN `0x21` và LIN `0x21` trên hai network là hai dòng khác nhau. CAN 11-bit `0x100` và 29-bit `0x100` cũng là hai dòng (TR-16). Test ở Task 4.4: `test_fixed_rows_keyed_by_network_and_id`.

---

### Task 4.0: Measurement chạy theo kiểu CANoe (Start chiếm, Stop nhả)

**Files:**
- Modify: `src/bm_app/measurement.py`, `tools/run_config.py`
- Test: `tests/app/test_measurement.py`

**Interfaces:**
- Produces:
  - `Measurement.prepare() -> ConnectReport`: dựng `NetworkRuntime` cho mọi network Active mà **không** mở bus. Database được nạp ở bước này. Lỗi cấu hình (không có channel, backend không có, LDF đầu tiên lỗi) được báo trong `failed`, các network khác vẫn được dựng. Gọi lại khi cấu hình đổi thì dựng lại.
  - `Measurement.start()`: mở bus (nếu chưa mở), áp dụng dòng Responder, kích hoạt, rồi chạy. Network mở lỗi được báo trong `ConnectReport.failed` và ở trạng thái ERROR; các network khác vẫn chạy. Lần Start sau thử mở lại network lỗi.
  - `Measurement.stop()`: với từng network: dừng scheduler và cyclic, deactivate, rồi `bus.close()`. Mỗi bước chạy kể cả khi bước trước lỗi; lỗi đầu tiên được ném ra ở cuối. Runtime vẫn còn để dock sửa tiếp.
  - Trạng thái `MeasurementState`: `IDLE` (chưa prepare), `STOPPED` (đã prepare, mọi channel đã nhả), `RUNNING`.
  - `connect()` và `disconnect()` cũ được giữ cho `tools/run_config.py` và test: `connect()` = `prepare()` rồi mở bus, `disconnect()` = `stop()` rồi bỏ mọi runtime.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_prepare_opens_no_channel`: bus giả ghi lại lệnh `open`; sau `prepare` chưa có lệnh nào.
  - `test_stop_releases_every_channel_and_keeps_runtimes`: sau Stop mọi bus ở trạng thái CLOSED, `runtime(1).responder` vẫn còn và giữ dòng đã đặt.
  - `test_start_reports_network_that_cannot_open_and_runs_others`.
  - `test_stop_closes_bus_even_if_deactivate_fails`.
  - `test_responder_rows_edited_while_stopped_apply_at_next_start`.
  - `test_restart_after_stop_reopens_channels`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Measurement runs like CANoe: Start claims channels, Stop releases them`.

### Task 4.1: `NetworkEditor`: logic của Network setup (không Qt)

**Files:**
- Create: `src/bm_app/network_editor.py`
- Test: `tests/app/test_network_editor.py`

**Interfaces:**
- Consumes: `MeasurementConfig`, `NetworkDef`, `ChannelRef`, `LinParams`, `CanParams`, `validate_networks`, `ScanResult`, `load_network_database` (để xem trước cảnh báo database).
- Produces:
  - `class NetworkEditor` với `__init__(config: MeasurementConfig, *, running: bool = False)`.
  - Thuộc tính `config: MeasurementConfig`, cập nhật sau mỗi thao tác. Tất cả là dataclass frozen, nên mỗi thao tác tạo ra config mới.
  - `add(kind: BusKind) -> int`: trả về id mới (`max(id) + 1`) và tên mặc định không trùng. Network mới chưa có channel. LIN mặc định là `LinParams()`, CAN mặc định là `CanParams()`.
  - `remove(network_id)`, `duplicate(network_id) -> int`: bản sao lấy tên `"<name> copy"` (nếu trùng thì thêm số), không mang channel (NET-10), mang theo database.
  - `rename(network_id, name)`, `set_channel(network_id, ref: ChannelRef | None)`, `set_params(network_id, params)`, `set_active(network_id, on)`, `set_databases(network_id, paths: tuple[str, ...])`. Thao tác sai thì ném `EditorError(message)` với chữ tiếng Anh.
  - Khi `running=True`, các thao tác `add`, `remove`, `duplicate`, `set_channel`, `set_params`, `set_active` ném `EditorError("Stop the measurement to change bus settings")`. `rename` và `set_databases` vẫn được phép.
  - `channel_choices(network_id, scan: ScanResult) -> list[ChannelChoice]`:
    - `ChannelChoice(ref, label, enabled, note)`;
    - chỉ gồm channel có `BusKind` đúng loại; CAN FD được phép trên channel không `fd_capable` nhưng có `note="no CAN FD"`;
    - channel đã gắn vào network khác thì `enabled=False` và `note="used by <name>"`;
    - channel `in_use` thì `note="In use"` nhưng vẫn `enabled` (driver quyết định lúc Start);
    - channel đang gắn mà scan không thấy thì thêm vào đầu danh sách với `note="(not found)"`.
  - `database_issues(network_id) -> list[DatabaseIssue]` đọc lại các file của network để hiện cảnh báo trùng ID (AT-08).
  - `problems() -> list[str]`: lỗi của `validate_networks` và network Active nhưng chưa có channel (NET-06: lưu được, Start sẽ báo).

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_add_gives_unique_default_names`: hai lần `add(CAN)` cho `CAN1` và `CAN2`. Nếu đã có `can1` (chữ thường) thì tên tiếp theo là `CAN2`.
  - `test_rename_rejects_empty_and_case_insensitive_duplicates`.
  - `test_duplicate_has_no_channel_and_keeps_databases`.
  - `test_one_channel_per_network`: `set_channel` dùng channel của network khác thì ném `EditorError` có tên network đó.
  - `test_channel_choices_mark_used_in_use_and_missing` (điểm review 2).
  - `test_bus_settings_locked_while_running_databases_allowed` (NET-11).
  - `test_database_issues_report_duplicate_ids`: hai DBC tạm cùng định nghĩa `0x1A0`, kết quả có cảnh báo nêu ID và tên hai file.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add NetworkEditor: add, remove, duplicate, rename networks and pick channels`.

### Task 4.2: Hộp thoại Network setup

**Files:**
- Create: `src/bm_gui/network_setup.py`
- Test: `tests/gui/test_network_setup.py`

**Interfaces:**
- Consumes: Task 4.1, `scan_channels`.
- Produces:
  - `class NetworkSetupDialog(QDialog)` với `__init__(config, *, running=False, scan: Callable[[], ScanResult] = scan_channels, parent=None)` và `result_config() -> MeasurementConfig`.
  - Bố cục dạng cây kiểu Simulation Setup của CANoe (Chi gửi ảnh 2026-12-17). Bên trái là cây, bên phải là thuộc tính của nút đang chọn:
    ```
    Networks
    ├─ CAN Networks
    │  └─ ● Body_CAN            [VN1610 (S/N 123) CAN 1]
    │     ├─ Channel: VN1610 (S/N 123) CAN 1
    │     └─ Databases
    │        ├─ body.dbc
    │        └─ body_ext.dbc   ⚠
    └─ LIN Networks
       └─ ● Seat_LIN            [VN1611 LIN 1]
          ├─ Channel: VN1611 (S/N 456) LIN 1
          └─ Databases
             └─ seat.ldf
    ```
    - Nút gốc `CAN Networks` / `LIN Networks`: chuột phải hoặc nút bên dưới để Add CAN / Add LIN.
    - Nút network (● Active, ○ Inactive): bên phải là Name, ô Active và thông số bus. Chuột phải có Remove, Duplicate, Active/Inactive.
    - LIN có Role, Baudrate (1000–20000), Version. CAN có Bitrate (combo 125k/250k/500k/1M, cho nhập tay), CAN FD kèm Data bitrate (1M/2M/4M/5M/8M), Listen only.
    - Nút `Channel`: bên phải là combo channel và nút Scan hardware (hardware channel mapping).
    - Nút `Databases`: bên phải là danh sách file với Add…, Remove, Up, Down, Reload và vùng cảnh báo. Mỗi file cũng là một nút con; file có cảnh báo mang dấu ⚠.
    - Chưa có nút Nodes, Interactive Generators, Replay. Dòng gửi CAN (tương đương Interactive Generator) thêm vào cây ở giai đoạn 5.
  - Remove hỏi xác nhận (NET-03).
  - Khi `running`: các ô thông số bus và ô Active bị tắt, có dòng `"Stop the measurement to change bus settings. Databases can be changed now."` (NET-11).
  - OK bị chặn khi `rename` lỗi; lỗi hiện ngay cạnh ô Name.
  - Scan chạy lúc mở hộp thoại và khi bấm Scan hardware. Lỗi scan của một backend hiện dạng chữ, không chặn hộp thoại.

**Các bước:**
- [ ] **Step 1: Viết test** dùng `scan` giả (2 LIN + 2 CAN, một CAN `in_use`):
  - `test_tree_groups_networks_by_type_with_channel_and_databases`: cây có `CAN Networks` và `LIN Networks`, mỗi network có nút Channel và Databases với đúng file.
  - `test_add_can_and_lin_then_ok_returns_config`: chọn channel, đổi bitrate thành 250000, bật FD 2M. `result_config()` có đúng hai network với các thông số đó.
  - `test_channel_used_by_other_network_is_disabled`: item trong combo bị tắt và có chữ `used by`.
  - `test_lin_fields_only_for_lin_and_can_fields_only_for_can`.
  - `test_bus_params_locked_while_connected` (điểm review 1).
  - `test_remove_asks_for_confirmation`: dùng `QMessageBox` giả trả về No, network vẫn còn.
  - `test_duplicate_id_warning_shown` (AT-08).
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add Network setup dialog`.

### Task 4.3: `Workspace`, thanh công cụ mới và vòng đời cấu hình

**Files:**
- Create: `src/bm_app/workspace.py`
- Modify: `src/bm_app/settings.py`, `src/bm_gui/main_window.py`, `src/bm_gui/main.py`
- Delete: `src/bm_gui/connect_dialog.py`, `src/bm_app/connection.py` cùng test của chúng (các test còn giá trị được chuyển sang file test mới)
- Test: `tests/app/test_workspace.py`, `tests/gui/test_main_window.py`

**Interfaces:**
- Consumes: Task 4.1–4.2, `load_config`, `save_config`, `from_project`, `Measurement`, `responses_from_responder`.
- Produces:
  - `settings.json` có thêm `last_config: str | None` và `recent: list[str]` (tối đa 8, mới nhất đứng đầu, bỏ file trùng). Đọc dễ dãi như hiện nay.
  - `class Workspace` (không Qt):
    - `config`, `path: Path | None`, `dirty: bool`;
    - `new_default(settings)`: một network `LIN1` từ Connect settings cũ (CFG-05);
    - `open(path)`: đọc `.bmcfg`, hoặc file `project.py` v1 qua `from_project`;
    - `save()`, `save_as(path)`: ghi atomic, cập nhật Recent và `last_config`;
    - `replace_config(config)` đánh dấu `dirty`;
    - `capture(measurement)`: lấy trạng thái đang chạy vào config trước khi lưu (dòng Responder, node mô phỏng, schedule đang chọn của từng network LIN; `can_send` giữ nguyên vì dock CAN Send làm ở giai đoạn 5).
  - `MainWindow`:
    - Thanh công cụ: `Network setup…`, `Start`, `Stop`, `Open…`, `Save` (GUI-03 bỏ Connect/Disconnect theo quyết định của Chi). Menu File có thêm `Save as…` và `Recent`.
    - Cấu hình mở ra hoặc vừa sửa xong thì gọi `Measurement.prepare()` (không chiếm channel), để các dock có runtime để sửa.
    - Start gọi `measurement.start()`. Nếu `ConnectReport` có `failed` hoặc `warnings` thì hiện một hộp thoại tổng hợp, mỗi network một dòng (MEA-01; việc mang sang từ phase 1). Stop gọi `measurement.stop()`.
    - Đổi database khi đang chạy (NET-11) thì gọi `measurement.set_network_databases`. Measurement không bị tạo lại. Đổi thông số bus khi đã Stop thì dựng lại bằng `prepare()`, giữ trạng thái dock qua `capture`.
    - Tiêu đề cửa sổ `Bus Monitor — <file>` kèm `*` khi chưa lưu.
    - Đóng app hoặc Open khi `dirty` thì hỏi Save / Discard / Cancel (CFG-07).
    - Mở app nạp `last_config` nếu file còn, nếu không thì `new_default`. Không tự Start (CFG-06).
    - `window_state` (bố cục dock) lưu vào cấu hình khi Save và khôi phục khi Open.
    - F9 Start, F10 và Esc Stop.

**Các bước:**
- [ ] **Step 1: Viết test**
  - App: `test_first_run_builds_lin1_from_old_settings`, `test_save_open_roundtrip_marks_clean_and_updates_recent` (Recent tối đa 8, không trùng), `test_open_v1_project_file`, `test_capture_takes_responder_rows_and_schedule`.
  - GUI:
    - `test_start_uses_workspace_config_and_reports_failures`: một network lỗi (backend không tồn tại) hiện trong hộp thoại tổng hợp, network kia vẫn chạy.
    - `test_stop_releases_channels_and_docks_stay_editable`.
    - `test_database_change_while_running_keeps_measurement` (điểm review 1).
    - `test_unsaved_changes_prompt_and_cancel_keeps_state` (điểm review 3).
    - `test_f9_starts_and_f10_stops`.
    - `test_startup_loads_last_config_without_starting`.
    - Chuyển các test còn giá trị từ `test_connection.py` và từ phần Connect dialog của `test_main_window.py`, ví dụ test channel in use báo lỗi rõ ràng.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. Xóa Connect dialog và `connection.py`.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Open, save and run whole configurations; Network setup replaces the Connect dialog`.

### Task 4.4: Trace hiển thị CAN và nhiều network

**Files:**
- Modify: `src/bm_app/trace_presenter.py`, `src/bm_gui/trace_models.py`, `src/bm_gui/trace_dock.py`
- Test: `tests/app/test_trace_presenter.py`, `tests/gui/test_trace_dock.py`

**Interfaces:**
- Produces:
  - Scroll có thêm cột `Network` ở đầu (tên network, nền theo màu network) và đổi tên cột `DLC` thành `Len`. Thứ tự cột: `Time (s), Network, Dir, ID, Frame, Len, Data, Checksum, Decoded, Note`.
  - `format_id(row) -> str`:
    - CAN 11-bit `0x1A0` (3 chữ số);
    - CAN 29-bit `0x18DAF110x` (8 chữ số và hậu tố `x`);
    - LIN `0x21` (TR-12).
    - Bộ lọc text cũng nhận `1a0`, `0x1a0` và `0x18daf110x`.
  - Data CAN FD hiện đủ 64 byte (TR-13). Remote frame hiện `Remote`. Error frame và chip state hiện ở cột Note bằng màu đỏ như lỗi LIN (TR-20).
  - Lọc theo network (TR-14): `row_matcher(text, errors_only, databases, networks: frozenset[int] = frozenset())`. TraceDock có nút `Networks ▾` dạng menu check, mặc định chọn tất cả.
  - Fixed (TR-16): `FixedTable` dùng khóa `(network, FrameKey)` và nhận cả `CanEvent`. `FixedModel` decode theo database của từng network (`DatabaseMap` thay vì một database). `id_matcher` cũng nhận `DatabaseMap`.
  - Sửa luôn lỗi nhỏ còn lại của giai đoạn 2: cache tên dùng cho bộ lọc bị cũ sau Reload database. Bộ lọc dựng lại khi database đổi.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_format_id_can_standard_extended_and_lin`.
  - `test_fd_row_shows_64_bytes_and_len`.
  - `test_network_filter_combines_with_text_and_errors_only`.
  - `test_fixed_rows_keyed_by_network_and_id` (điểm review 5).
  - `test_can_rows_decode_with_their_network_dbc`: dùng `samples/demo_body.dbc`; dòng `0x1A0` mở ra thấy signal của `BodyStatus`.
  - `test_filter_sees_renamed_frame_after_reload`.
  - GUI: `test_network_column_shows_name_and_color`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass. Đo lại: refresh 2000 event trên ring đầy vẫn dưới 10 ms (giai đoạn 3 đo được 2,6 ms). Ghi số đo vào commit message.
- [ ] **Step 5:** Commit `Trace shows CAN and every network: Network column, CAN ids, FD data, network filter, Fixed by network`.

### Task 4.5: Trace thêm (View → New Trace window)

**Files:**
- Modify: `src/bm_gui/trace_dock.py`, `src/bm_gui/main_window.py`, `src/bm_app/workspace.py`
- Test: `tests/gui/test_trace_windows.py`

**Interfaces:**
- Consumes: Task 4.3–4.4, `TraceWindowConfig(title, networks, text, errors_only)` đã có trong config.
- Produces:
  - Menu `View → New Trace window` mở một `TraceDock` mới dùng chung `TraceStore`, có view riêng. Hộp thoại nhỏ hỏi tên và network.
  - Dock thêm đóng được. Bộ lọc của nó lưu vào `config.traces` khi Save và được mở lại khi Open (CFG-02).
  - Nút Clear ở bất kỳ Trace nào cũng xóa bộ nhớ chung và bộ đếm của mọi network. Mọi Trace cùng trống (TR-19).
  - `MainWindow.trace_docks: list[TraceDock]` (dock đầu tiên là Trace chính, không đóng được).

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_new_trace_window_shows_only_its_networks` (AT-12, phần lọc).
  - `test_clear_empties_every_trace_window` (điểm review 4): thêm event, Clear từ Trace thêm, mọi model có 0 dòng.
  - `test_trace_windows_saved_and_restored`.
  - `test_ring_wrap_does_not_reset_extra_traces`: đếm `modelReset` như ở giai đoạn 3.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Extra Trace windows sharing the trace memory, saved in the configuration`.

### Task 4.6: Ô chọn network trong các dock, thống kê CAN

**Files:**
- Modify: `src/bm_core/stats.py`, `src/bm_app/signal_monitor.py`, `src/bm_gui/scheduler_dock.py`, `src/bm_gui/responder_dock.py`, `src/bm_gui/stats_dock.py`, `src/bm_gui/main_window.py`
- Test: `tests/core/test_stats.py` (hoặc file test stats hiện có), `tests/gui/test_scheduler_dock.py`, `tests/gui/test_responder_dock.py`, `tests/gui/test_stats_dock.py`

**Interfaces:**
- Produces:
  - Scheduler và Responder có combo `Network` ở đầu, chỉ liệt kê network LIN (GUI-01). Đổi network thì dock hiện runtime của network đó. Khi không có network LIN, dock bị tắt kèm dòng giải thích.
  - Signals & statistics có combo gồm mọi network (GUI-02).
  - `Stats` tính được cho CAN: `Stats.for_can(bitrate, data_bitrate=None)`. Thời gian bận của một frame được ước lượng:
    - CAN cổ điển: `(47 + 8n) × 1.2` bit theo bitrate (11-bit) và `(67 + 8n) × 1.2` (29-bit). Hệ số 1,2 là stuff bit ước lượng;
    - CAN FD: phần arbitration tính theo bitrate. Phần data (`8n` cộng CRC 21 hoặc 17 bit) tính theo data bitrate khi có BRS.
    - Error frame tính 20 bit.
  - `NetworkRuntime.stats` dùng `Stats.for_can` cho network CAN và nhận `CanEvent` (hiện chỉ nhận LIN).
  - `SignalMonitor` decode được frame CAN qua `MergedDatabase` của network.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_can_bus_load_at_500k`: 1000 frame 8 byte 11-bit trong một giây cho bus load khoảng `1000 × 111 × 1.2 / 500000 ≈ 26.6 %` (sai số 1 %).
  - `test_can_fd_brs_counts_data_phase_at_data_bitrate`.
  - `test_scheduler_dock_lists_only_lin_networks_and_switches_runtime`.
  - `test_responder_dock_follows_selected_network`.
  - `test_stats_dock_shows_can_signals_from_dbc`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Docks pick their network; statistics and signals for CAN`.

### Task 4.7: Thanh trạng thái theo network và tài liệu thử nghiệm

**Files:**
- Create: `src/bm_gui/status_bar.py`
- Modify: `src/bm_gui/main_window.py`, `docs/vn1611-thu-nghiem.md`
- Test: `tests/gui/test_status_bar.py`

**Interfaces:**
- Produces:
  - `NetworkStatusBar(QWidget)` có `update_from(measurement, config)`. Mỗi network một nhãn (MEA-06):
    - CAN: `Body_CAN ● 2140 fr/s 38%`;
    - LIN: `Seat_LIN ● Master 19200`.
  - Chấm màu: xám là đã dừng, xanh là đang chạy, đỏ là lỗi. Di chuột vào nhãn lỗi thì hiện `last_error`.
  - Network Inactive không có nhãn. Network Active mà Start không mở được có nhãn đỏ, tooltip là lý do từ `ConnectReport`.
  - Tài liệu: mục "Giai đoạn 4" trong `docs/vn1611-thu-nghiem.md`:
    - AT-01: tạo cấu hình 3 network bằng Network setup, Save, đóng app, Open lại;
    - AT-04: CAN và LIN cùng chạy trên VN1611, xem thứ tự trong Trace chung;
    - AT-08: hai DBC trùng ID;
    - AT-12: Trace thêm chỉ lọc LIN, rồi Clear.
  - `tools/run_config.py` vẫn giữ để đo không cần giao diện.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_label_per_active_network_with_state_color`.
  - `test_failed_network_tooltip_shows_reason`.
  - `test_can_label_shows_frames_per_second_and_load`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt và viết tài liệu.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Status bar per network; phase 4 HW test steps`.

---

## Kiểm tra cuối giai đoạn

- `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -q -m "not hil"`: mọi test pass, nhiều hơn 493.
- Lint sạch. Import-linter giữ 5 contract.
- Chạy thử app trên Linux offscreen bằng một script ngắn: mở cấu hình có 1 LIN ảo và 2 CAN ảo, Start trong 2 giây, Stop, Save, Open lại. Không có exception. Chụp ảnh cửa sổ để gửi Chi xem bố cục.
- Cổng của lộ trình: Chi chạy AT-01, AT-04, AT-08 và AT-12 trên máy Windows. AT-04 cần phần cứng. AT-01, AT-08 và AT-12 chạy được với backend ảo.

## Ghi chú

- Thứ tự Trace giữa các thiết bị: giữ cách hiện tại (không watermark), theo quyết định của Chi ngày 2026-12-17. NFR-15 (event cách nhau trên 1 ms luôn đúng thứ tự) chỉ được bảo đảm khi độ trễ giữa hai thiết bị nhỏ hơn một lượt drain (50 ms). Số đo AT-10 sẽ cho biết có cần thêm watermark (có thể bật/tắt) ở giai đoạn 6 hay không.
- Dock CAN Send là giai đoạn 5. Giai đoạn 4 chỉ giữ nguyên `can_send` trong file cấu hình khi Open và Save.
