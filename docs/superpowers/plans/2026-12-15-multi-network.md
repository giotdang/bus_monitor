# Bus Monitor nhiều network: kế hoạch triển khai (giai đoạn 0–1 chi tiết, 2–6 lộ trình)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Mục tiêu:** Đưa app từ một bus LIN lên nhiều network CAN và LIN chạy cùng lúc, mỗi network gắn một channel Vector và 0..n file DBC/LDF.

**Kiến trúc:** Lõi trung lập (`Bus`, `LinEvent | CanEvent` có trường `network`, `NetworkDef`). `Measurement` giữ nhiều `NetworkRuntime` và một `TraceStore` chung theo đồng hồ chung. LIN giữ wrapper XL ctypes hiện có. CAN dùng python-can. DBC dùng cantools.

**Tech stack:** Python 3.12, PySide6-Essentials, ldfparser, python-can 4.6.x, cantools 46.x, pytest, ruff, mypy, import-linter.

**Spec:**
- Design: `docs/superpowers/specs/2026-12-15-multi-network-design.md`
- Đặc tả yêu cầu (mã NET/HW/MEA/CAN/CTX/DB/TR/CFG/GUI, NFR-11..22, AT-01..13): https://claude.ai/artifact/DobKFNJofAq1Y8eM416hE3

**Cách chia kế hoạch.** Tài liệu này chi tiết tới từng bước cho giai đoạn 0 và 1, vì mọi thứ sau phụ thuộc vào kiểu và tên mà hai giai đoạn này đặt ra. Các giai đoạn 2–6 chỉ ghi task, file và cổng nghiệm thu. Mỗi giai đoạn đó sẽ có kế hoạch chi tiết riêng (`docs/superpowers/plans/…-phase-N.md`), viết khi giai đoạn trước đã merge, dựa trên code thật lúc đó.

## Ràng buộc chung

- Python `>=3.12`. Phụ thuộc mới phải có wheel Windows, được ghim trong `requirements*.txt` và tải được qua `download_packages.bat` (NFR-21).
- Chữ trên giao diện bằng tiếng Anh. Comment, docstring và commit message bằng tiếng Anh như code hiện tại. Tài liệu trong `docs/` bằng tiếng Việt.
- Phân tầng `bm_gui → bm_app → bm_hw → bm_core`, kiểm tra bằng import-linter. `bm_core` không import `PySide6`, `ctypes` hay `can`. `bm_app` không import `PySide6`.
- **Stop** chỉ deactivate (giữ port). **Disconnect** nhả port và driver, kể cả khi bước trước lỗi. `atexit` đóng mọi bus (Q5, MEA-03, MEA-04, MEA-07).
- Channel không có init access thì báo lỗi và không mở, cho cả CAN lẫn LIN (Q4, HW-14).
- Mỗi giai đoạn là **một PR tách từ `main` mới nhất**, không stack. Mỗi task là một commit trong PR đó.
- Mọi test chạy bằng `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -m "not hil"`. Hiện có 334 test pass (2026-12-15) và không test nào được hỏng.
- Lint trước khi commit: `uv run --no-sync ruff check . && uv run --no-sync ruff format --check . && uv run --no-sync mypy && uv run --no-sync lint-imports`.

## Điểm cần review kỹ

Năm tình huống spec ngụ ý nhưng dễ bị bỏ sót. Mỗi tình huống có test ở task được ghi kèm.

1. **Một network mở lỗi giữa danh sách.** Network đứng trước đã claim channel phải giữ nguyên, network đứng sau vẫn được thử mở. Disconnect sau đó nhả đúng các channel đã mở. Test ở Task 1.6: `test_connect_continues_after_failing_network`.
2. **Event của hai network đến lệch lô.** `drain` gom và sắp theo `t_us`. Hai event cùng `t_us` thì giữ thứ tự network theo id, để Trace không nhảy giữa các lần vẽ. Test ở Task 1.6: `test_drain_merges_by_time_then_network`.
3. **File `.bmcfg` có network trùng tên hoặc hai network cùng channel** (sửa tay hoặc chép file). File vẫn mở được, có danh sách lỗi; Connect bị chặn cho tới khi sửa. Test ở Task 1.5: `test_load_reports_duplicate_channel_without_raising`.
4. **Ring trace quay vòng khi đang có Trace lọc theo network.** View không được trỏ vào hàng đã bị ghi đè. Test ở Task 1.4: `test_view_with_network_filter_survives_wrap`.
5. **Lỗi khi chạy ở một network trong khi GUI đang drain.** Network đó sang ERROR, các network khác vẫn RUNNING, timer GUI không dừng. Test ở Task 1.7: `test_one_network_failing_keeps_timer_running`.

---

## Giai đoạn 0: đổi tên package (PR riêng)

### Task 0.1: `lin_*` → `bm_*`

**Files:**
- Đổi tên: `src/lin_core` → `src/bm_core`, `src/lin_hw` → `src/bm_hw`, `src/lin_app` → `src/bm_app`, `src/lin_gui` → `src/bm_gui` (dùng `git mv`)
- Sửa: mọi file `.py` trong `src/`, `tests/`, `tools/`; `pyproject.toml` (wheel `packages`, mypy `packages`, importlinter `root_packages`/`layers`/`source_modules`, `[project.scripts]` → `bus-monitor = "bm_gui.main:main"`, `name = "bus-monitor"`, `description`); `.github/workflows/ci.yml` (`--cov=`); `setup.bat` dòng 101; `run.bat` nếu gọi tên cũ; `README.md` (bảng package, tên app); `docs/vn1611-thu-nghiem.md`

**Interfaces:** Produces: các package `bm_core`, `bm_hw`, `bm_app`, `bm_gui`, với module bên trong giữ nguyên tên.

- [ ] **Step 1:** `git mv` bốn thư mục, rồi `grep -rl "lin_core\|lin_hw\|lin_app\|lin_gui" src tests tools pyproject.toml .github setup.bat run.bat README.md docs/vn1611-thu-nghiem.md | xargs sed -i -E 's/\blin_(core|hw|app|gui)\b/bm_\1/g'`.
- [ ] **Step 2:** Đổi tên hiển thị: `setWindowTitle("LIN Monitor")` → `"Bus Monitor"`. `APP_NAME` trong `bm_hw/vector/bus.py` vẫn giữ `"LIN Monitor"` (tên app trong Vector Hardware Config, đổi sẽ làm mất cấu hình của Chi). Thư mục settings giữ `LIN Monitor` để `settings.json` cũ vẫn được đọc (CFG-05).
- [ ] **Step 3:** `uv pip install -e ".[dev,gui]"`, chạy lint và toàn bộ test. Kỳ vọng: 334 passed, lint sạch.
- [ ] **Step 4:** Commit `Rename packages lin_* to bm_* for multi-network support` và mở PR.

---

## Giai đoạn 1: lõi trung lập và Measurement (một PR, từ `main` sau khi PR giai đoạn 0 đã merge)

Cổng nghiệm thu: app chạy một network LIN qua `Measurement` giống hệt hôm nay (toàn bộ test GUI cũ vẫn pass, chỉ sửa chỗ khởi tạo). Chi thử lại Master và Responder trên VN1611.

### Task 1.1: Định nghĩa network

**Files:**
- Create: `src/bm_core/network.py`
- Test: `tests/core/test_network.py`

**Interfaces:**
- Produces:
  ```python
  class BusKind(Enum): CAN = "CAN"; LIN = "LIN"
  @dataclass(frozen=True, slots=True) class ChannelRef: backend: str; channel_id: str
  @dataclass(frozen=True, slots=True) class LinParams: role: Role = Role.MASTER; baudrate: int = 19200; version: LinVersion = LinVersion.V2_2
  @dataclass(frozen=True, slots=True) class CanParams: bitrate: int = 500_000; fd: bool = False; data_bitrate: int | None = None; listen_only: bool = False; sample_point: float | None = None
  @dataclass(frozen=True, slots=True) class NetworkDef:
      id: int; name: str; kind: BusKind; channel: ChannelRef | None
      params: LinParams | CanParams; databases: tuple[str, ...] = (); enabled: bool = True
  @dataclass(frozen=True, slots=True) class ConfigIssue: network: int | None; field: str; message: str  # message in English
  def validate_networks(networks: Sequence[NetworkDef]) -> list[ConfigIssue]
  def next_network_name(kind: BusKind, existing: Iterable[str]) -> str   # "CAN1", "LIN2"… (NET-02)
  def next_network_id(existing: Iterable[int]) -> int                    # max+1, 1..255
  ```
  `CanParams.__post_init__` ném `ValueError` khi `fd and data_bitrate is None`, hoặc `bitrate` ngoài 10 000..1 000 000, hoặc `data_bitrate` ngoài 1..8 Mbit/s. `LinParams` kiểm tra baudrate 1000..20000 (NET-07).

- [ ] **Step 1: Viết test hỏng**
  - `test_validate_flags_duplicate_names_case_insensitive`: hai network tên `"Body"` và `"body"` cho ra một `ConfigIssue` có `field == "name"` (NET-04).
  - `test_validate_flags_channel_used_twice`: hai network cùng `ChannelRef("vector","1:0:0")` cho ra issue `field == "channel"` (NET-05).
  - `test_validate_flags_params_kind_mismatch`: `kind=CAN` đi với `LinParams` cho ra issue `field == "params"`.
  - `test_validate_ignores_disabled_for_channel_clash`: network có `enabled=False` không tính khi xét trùng channel (NET-09).
  - `test_validate_flags_wrong_database_extension`: CAN kèm `"a.ldf"` hoặc LIN kèm `"a.dbc"` cho ra issue `field == "databases"` (DB-01).
  - `test_can_params_requires_data_bitrate_when_fd`: dùng `pytest.raises(ValueError)`.
  - `test_next_network_name`: `next_network_name(BusKind.CAN, ["CAN1","LIN1"]) == "CAN2"`.
  - `test_empty_name_is_an_issue`: tên `"  "` cho ra issue.
- [ ] **Step 2:** `uv run --no-sync pytest tests/core/test_network.py -v`. Kỳ vọng FAIL (ImportError).
- [ ] **Step 3:** Viết `bm_core/network.py` theo Interfaces. Chỉ được import từ `bm_core.types`.
- [ ] **Step 4:** Chạy lại. Kỳ vọng PASS.
- [ ] **Step 5:** Commit `Add network definitions and validation`.

### Task 1.2: Event có `network`, thêm `CanEvent`, đổi `BusConfig` → `LinConfig`

**Files:**
- Modify: `src/bm_core/types.py`, và mọi chỗ dùng `BusConfig` (`grep -rl BusConfig src tests`)
- Test: `tests/core/test_types.py`

**Interfaces:**
- Produces:
  ```python
  LinConfig  # tên mới của BusConfig, giữ nguyên các trường
  LinEvent   # thêm trường cuối: network: int = 0
  class CanEventKind(Enum): FRAME=1; ERROR_FRAME=2; ERROR_ACTIVE=3; ERROR_PASSIVE=4; BUS_OFF=5; BUS_ERROR=6; MARKER=7
  @dataclass(frozen=True, slots=True) class CanEvent:
      t_us: int; kind: CanEventKind; can_id: int = 0; extended: bool = False; remote: bool = False
      fd: bool = False; brs: bool = False; esi: bool = False; data: bytes = b""
      direction: Direction = Direction.RX; network: int = 0
      @property dlc -> int; @property is_error -> bool
  BusEvent = LinEvent | CanEvent
  CAN_FD_LENGTHS: tuple[int, ...] = (0,1,2,3,4,5,6,7,8,12,16,20,24,32,48,64)
  def with_network(event: BusEvent, network: int) -> BusEvent   # dataclasses.replace
  ```
  `CanEvent.__post_init__`: `can_id` ≤ 0x7FF khi không extended, ≤ 0x1FFFFFFF khi extended. `len(data)` ≤ 8 khi không fd; khi fd thì `len(data)` phải nằm trong `CAN_FD_LENGTHS`. Sai thì `ValueError`.

- [ ] **Step 1: Viết test hỏng**
  - `test_can_event_rejects_11bit_overflow`: `CanEvent(0, CanEventKind.FRAME, can_id=0x800)` ném lỗi.
  - `test_can_event_fd_length`: `data=bytes(64), fd=True` hợp lệ; `data=bytes(9), fd=False` lỗi; `data=bytes(13), fd=True` lỗi.
  - `test_can_event_is_error`: `ERROR_FRAME` và `BUS_OFF` là lỗi, `FRAME` thì không.
  - `test_with_network_keeps_fields`: `with_network(LinEvent(5, EventKind.FRAME, 0x21, b"\x01"), 3)` có `network == 3` và các trường khác giữ nguyên.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. Đổi tên `BusConfig` → `LinConfig` bằng sed trong `src` và `tests`, không để alias.
- [ ] **Step 4:** Chạy toàn bộ test. Kỳ vọng mọi test pass.
- [ ] **Step 5:** Commit `Add CanEvent and network id to events`.

### Task 1.3: Lớp gốc `Bus`, mở rộng `ChannelInfo`

**Files:**
- Modify: `src/bm_core/bus.py`, `src/bm_hw/vector/bus.py` (`_to_channel_info`), `src/bm_app/registry.py` (`_simulated_channels`)
- Test: `tests/hw/test_bus_contract.py` (thêm test), `tests/app/test_registry.py`

**Interfaces:**
- Produces:
  ```python
  class Bus[C](ABC):           # vòng đời: state, config, open(C), start, stop, close, read_events(timeout_s) -> list[BusEvent], now_us
      kind: ClassVar[BusKind]  # và hook _do_open/_do_start/_do_stop/_do_close/_do_read_events, chuyển từ LinBus
  class LinBus(Bus[LinConfig]) # giữ nguyên phần traffic LIN; kind = BusKind.LIN
  @dataclass(frozen=True, slots=True) class ChannelInfo:
      backend: str; channel_id: str; device: str
      bus_kinds: frozenset[BusKind] = frozenset({BusKind.LIN})
      roles: tuple[Role, ...] = (Role.MASTER, Role.SLAVE); in_use: bool = False; active: bool = False
      capabilities: BusCapabilities = BusCapabilities()
      fd_capable: bool = False
      device_key: str = ""     # gom channel theo thiết bị trong GUI, ví dụ "VN1611 #12345"
      @property ref -> ChannelRef
  ```
  Hợp đồng thời gian (ghi vào docstring `Bus`): `t_us` của event và `now_us()` tính bằng micro giây **kể từ `start()` của chính bus đó**. Các backend hiện có đều đã làm vậy.

- [ ] **Step 1: Viết test hỏng**
  - `test_contract_time_starts_near_zero_after_start` trong `test_bus_contract.py`: sau `start()`, `0 <= bus.now_us() < 1_000_000`.
  - `test_simulated_channel_is_lin` trong `test_registry.py`: `scan_channels().channels[0].bus_kinds == frozenset({BusKind.LIN})`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Tách `Bus` khỏi `LinBus`, thêm các trường cho `ChannelInfo`. `VectorXlBus._to_channel_info` đặt `device_key=f"{name} #{serial}"`, `bus_kinds={LIN}`. Riêng CAN của phần Vector chờ tới giai đoạn 3.
- [ ] **Step 4:** Chạy toàn bộ test. Kỳ vọng pass.
- [ ] **Step 5:** Commit `Split protocol-neutral Bus base from LinBus`.

### Task 1.4: TraceStore 32 byte, thêm network và CAN

**Files:**
- Modify: `src/bm_core/trace_store.py`, `src/bm_app/trace_presenter.py` (đọc `Row` mới), `src/bm_gui/trace_models.py` (chỉ sửa chỗ unpack `Row`)
- Test: `tests/core/test_trace_store.py`

**Interfaces:**
- Produces:
  ```python
  ROW_BYTES == 32
  DEFAULT_FD_POOL_BYTES = 16 * 1024 * 1024
  class TraceStore:
      def __init__(self, capacity: int = DEFAULT_CAPACITY, fd_pool_bytes: int = DEFAULT_FD_POOL_BYTES)
      def extend(self, events: Iterable[BusEvent]) -> None
      def __getitem__(self, position) -> BusEvent
      # row(), rows(), row_by_seq(), view(), clear(), dropped… giữ nguyên tên
  @dataclass(frozen=True, slots=True) class Row:   # thay tuple cũ, đọc rõ tên trường
      t_us: int; network: int; bus: BusKind; kind: EventKind | CanEventKind
      frame_id: int | None; extended: bool; remote: bool; fd: bool; brs: bool; esi: bool
      direction: Direction; data: bytes; checksum: int | None; checksum_model: ChecksumModel | None
      payload_lost: bool       # hàng FD có payload đã bị ring phụ ghi đè
  @dataclass(frozen=True, slots=True) class TraceFilter: (các trường cũ) + networks: frozenset[int] = frozenset()  # rỗng = mọi network
  ```
  Bố cục hàng: `<q B B H I B B B 8s I` là `t_us, network, kind_code, flags, frame_id, dlc, length, checksum, data8, fd_offset`, tổng 32 byte. `kind_code`: bit 7 = CAN, 7 bit thấp = giá trị enum. `flags` gồm `extended, remote, fd, brs, esi, direction(TX), has_checksum, checksum_model(2 bit)`. Payload dài hơn 8 byte ghi vào ring `bytearray` riêng. `fd_offset` là vị trí tuyệt đối (đếm tăng mãi). Khi `fd_offset < pool_written - fd_pool_bytes` thì `payload_lost=True` và `data` trả về 8 byte đầu.

- [ ] **Step 1: Viết test hỏng**
  - `test_row_is_32_bytes`: `ROW_BYTES == 32`.
  - `test_roundtrip_lin_and_can`: thêm `LinEvent(…, network=1)` và `CanEvent(…, can_id=0x18DAF110, extended=True, fd=True, brs=True, data=bytes(range(64)), network=2)`. Đọc lại bằng `store[0]` và `store[1]` thì bằng đúng event gốc.
  - `test_fd_payload_lost_when_pool_wraps`: `fd_pool_bytes=128`, thêm ba frame 64 byte. `store.row(0).payload_lost is True` và `store.row(2).data == bytes(range(64))`.
  - `test_filter_by_network`: `TraceFilter(networks=frozenset({2}))` chỉ khớp hàng network 2.
  - `test_view_with_network_filter_survives_wrap` (Điểm review 4): `capacity=4`, xen kẽ 10 event network 1 và 2, view lọc network 2. `len(view) == 2` và mọi `view[i].network == 2`.
  - Các test LIN cũ trong file sửa cách unpack sang `Row` có tên trường và vẫn pass.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. `trace_presenter` và `trace_models` đổi unpack tuple sang thuộc tính `Row`. Hiển thị vẫn chỉ cho LIN; CAN chờ giai đoạn 4.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass. Đo nhanh: `extend` 1 triệu `LinEvent` mất dưới 3 giây trên máy dev (ghi số đo vào commit message, không assert).
- [ ] **Step 5:** Commit `TraceStore: 32-byte rows with network, CAN and FD payload ring`.

### Task 1.5: File cấu hình `.bmcfg` và chuyển đổi cấu hình cũ

**Files:**
- Create: `src/bm_core/config.py`
- Modify: `src/bm_core/project.py` (chỉ giữ để đọc v1, thêm `def to_measurement_config(p: ProjectConfig) -> MeasurementConfig`), `src/bm_app/settings.py` (thêm `last_config: str = ""`, `recent: tuple[str, ...] = ()`, `def network_from_connect_settings(s: ConnectSettings) -> NetworkDef`)
- Test: `tests/core/test_config.py`, `tests/app/test_settings.py`

**Interfaces:**
- Produces:
  ```python
  SCHEMA_VERSION = 2
  @dataclass(frozen=True, slots=True) class LinNetworkState: responses: tuple[ResponseConfig, ...] = (); simulated_nodes: tuple[str, ...] = (); schedule: str | None = None
  @dataclass(frozen=True, slots=True) class CanSendRow:   # dùng ở giai đoạn 5, khai báo ngay để schema ổn định
      name: str = ""; can_id: int = 0; extended: bool = False; fd: bool = False; brs: bool = False
      data: bytes = b""; cycle_ms: int = 0; enabled: bool = False
  @dataclass(frozen=True, slots=True) class TraceWindowConfig: title: str; networks: tuple[int, ...] = (); text: str = ""; errors_only: bool = False
  @dataclass(frozen=True, slots=True) class MeasurementConfig:
      networks: tuple[NetworkDef, ...] = ()
      lin_state: Mapping[int, LinNetworkState] = {}       # khóa = NetworkDef.id
      can_send: Mapping[int, tuple[CanSendRow, ...]] = {}
      traces: tuple[TraceWindowConfig, ...] = ()
      window_state: str | None = None
  @dataclass(frozen=True, slots=True) class LoadResult: config: MeasurementConfig; issues: list[ConfigIssue]
  def save_config(path: str | Path, config: MeasurementConfig) -> None   # atomic: ghi file tạm rồi os.replace; đường dẫn database tương đối nếu được (CFG-03)
  def load_config(path: str | Path) -> LoadResult    # schema 1 thì chuyển qua project.py; schema > 2 thì ném ConfigError có tên trường (CFG-04)
  class ConfigError(ValueError)
  ```

- [ ] **Step 1: Viết test hỏng**
  - `test_roundtrip_two_networks`: một CAN FD và một LIN kèm `lin_state` và `traces`. `load_config(save_config(...)).config == original`.
  - `test_database_paths_relative_to_config`: config ở `tmp/a/x.bmcfg`, DBC ở `tmp/a/db/b.dbc`. Trong JSON lưu `"db/b.dbc"`, khi đọc lại ra đường dẫn tuyệt đối.
  - `test_newer_schema_is_rejected`: `schema_version: 3` ném `ConfigError` có chữ `"schema_version"`.
  - `test_missing_fields_take_defaults`: `{"schema_version":2,"networks":[{"id":1,"name":"L","kind":"LIN"}]}` đọc được, `params == LinParams()`.
  - `test_v1_project_becomes_one_lin_network`: một file `ProjectConfig` cũ đọc ra đúng một network LIN tên `"LIN1"`, có LDF và responses.
  - `test_load_reports_duplicate_channel_without_raising` (Điểm review 3): hai network cùng channel thì `issues` có một mục `field == "channel"`.
  - Trong `test_settings.py`, `test_network_from_old_connect_settings` (CFG-05): `ConnectSettings(backend="vector", channel_id="1:0:0", role=SLAVE, baudrate=10417, ldf_path="x.ldf")` cho ra `NetworkDef(id=1, name="LIN1", kind=LIN, channel=ChannelRef("vector","1:0:0"), params=LinParams(SLAVE, 10417, V2_2), databases=("x.ldf",))`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. Dùng lại lớp `_Reader` của `project.py`: chuyển nó sang `bm_core/_json_reader.py` để hai module cùng dùng.
- [ ] **Step 4:** Chạy, kỳ vọng PASS.
- [ ] **Step 5:** Commit `Add .bmcfg measurement config with v1 and settings migration`.

### Task 1.6: `Measurement` và `NetworkRuntime`

**Files:**
- Create: `src/bm_app/measurement.py`
- Modify: `src/bm_app/dispatcher.py` (nhận `network: int`, gắn vào mọi event bằng `with_network`; event lỗi tự tạo cũng mang network), `src/bm_app/registry.py` (thêm `def create_bus_for_network(net: NetworkDef, ldf: LdfModel | None) -> Bus`, `NetworkSetupError`), `src/bm_app/connection.py` (giữ `ConnectionRequest`, thêm `def config_from_request(r: ConnectionRequest) -> MeasurementConfig`)
- Delete: `src/bm_app/session.py` (`tests/app/test_session.py` chuyển thành `tests/app/test_measurement.py` với cùng các ca, viết lại theo Measurement)
- Test: `tests/app/test_measurement.py`, `tests/app/test_dispatcher.py`

**Interfaces:**
- Consumes: `NetworkDef`, `validate_networks` (1.1); `BusEvent`, `with_network` (1.2); `Bus`, `LinBus` (1.3); `TraceStore` (1.4); `MeasurementConfig` (1.5).
- Produces:
  ```python
  class NetworkState(Enum): DISCONNECTED=1; CONNECTED=2; RUNNING=3; ERROR=4
  class NetworkRuntime:
      definition: NetworkDef; bus: Bus; ldf: LdfModel | None; stats: Stats
      dispatcher: EventDispatcher; state: NetworkState; last_error: Exception | None
      scheduler: Scheduler | None; responder: SlaveResponder | None   # chỉ LIN; None với CAN
      config: LinConfig | None                                          # tương đương session.config cũ, cho các dock LIN
  @dataclass(frozen=True, slots=True) class ConnectReport: failed: dict[int, str]   # network id -> lỗi (English)
  class MeasurementState(Enum): IDLE=1; CONNECTED=2; RUNNING=3
  class Measurement:
      def __init__(self, config: MeasurementConfig, *, bus_factory: Callable[[NetworkDef, LdfModel | None], Bus] = create_bus_for_network,
                   clock_ns: Callable[[], int] = time.perf_counter_ns, trace_capacity: int = DEFAULT_CAPACITY)
      config: MeasurementConfig; trace: TraceStore; networks: dict[int, NetworkRuntime]; state: MeasurementState
      def connect(self) -> ConnectReport       # mở mọi network enabled theo thứ tự; issues của validate_networks chặn cả lần connect (ném NetworkSetupError)
      def start(self, *, clear: bool = True) -> None   # t0 = clock_ns(); với mỗi network CONNECTED: responder.apply_all (LIN), bus.start, ghi offset_us = (clock_ns() - t0)//1000, dispatcher.start
      def stop(self) -> None                   # mỗi network trong try/finally riêng; lỗi đầu tiên được ném lại sau khi mọi network đã dừng
      def disconnect(self) -> None             # stop + bus.close cho mọi network, kể cả khi stop lỗi
      def drain(self, max_events: int = 20_000) -> list[BusEvent]
      def runtime(self, network_id: int) -> NetworkRuntime
  ```
  Thuật toán `drain`: lấy từ dispatcher của từng network, cộng `offset_us` của network vào `t_us`, cập nhật `stats` của network bằng event của nó, rồi gom tất cả và `sort(key=lambda e: (e.t_us, e.network))` (sort ổn định), sau đó `trace.extend`. Network nào có `dispatcher.error` hoặc lỗi scheduler thì sang ERROR, gọi `scheduler.stop()` và `bus.stop()` riêng cho nó, network khác không bị đụng tới (MEA-05).

- [ ] **Step 1: Viết test hỏng**, dùng `SimulatedBus` và `FakeClock`, với một `bus_factory` giả cho phép bắt lỗi theo id:
  - `test_connect_continues_after_failing_network` (Điểm review 1): ba network LIN, factory ném lỗi ở network 2. `report.failed == {2: "…"}`, network 1 và 3 ở CONNECTED. Sau `disconnect()` cả ba bus đều CLOSED.
  - `test_validation_issues_block_connect`: hai network cùng channel thì `connect()` ném `NetworkSetupError`.
  - `test_start_stop_keeps_channels_disconnect_releases` (MEA-03/04): sau `stop()` mọi bus ở OPEN, sau `disconnect()` ở CLOSED.
  - `test_disconnect_closes_even_if_stop_fails`: `bus._do_stop` của một network ném lỗi; `disconnect()` vẫn đóng mọi bus rồi mới ném lỗi đó.
  - `test_drain_merges_by_time_then_network` (Điểm review 2): network 1 có event t=100 và 300, network 2 có t=100 và 200 (đã tính offset). Thứ tự ra là `[(100,1),(100,2),(200,2),(300,1)]`, và `trace` có đúng thứ tự đó.
  - `test_events_carry_network_id`: mọi event từ network 7 có `.network == 7`.
  - `test_runtime_failure_isolated` (MEA-05): bus của network 1 ném lỗi trong `read_events`. Sau `drain`, network 1 ở ERROR và có event `BUS_ERROR` mang `network == 1`, network 2 vẫn RUNNING.
  - `test_disabled_network_is_skipped` (NET-09).
  - Các ca hiện có trong `test_session.py` (start/stop/clear, master schedule chạy, responder áp dụng trước start) chuyển sang chạy trên Measurement có một network.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. LDF của network LIN nạp từ `databases[0]` qua `load_ldf` (các file khác bỏ qua cho tới giai đoạn 2). Lỗi nạp LDF thì network đó vào `failed`.
- [ ] **Step 4:** Chạy toàn bộ test `tests/app`. Kỳ vọng PASS.
- [ ] **Step 5:** Commit `Add Measurement with per-network runtimes and merged trace`.

### Task 1.7: GUI chạy trên Measurement (vẫn một network)

**Files:**
- Modify: `src/bm_gui/main_window.py` (giữ `Measurement` thay `Session`; signal `measurement_changed = Signal(object)`; `events_drained` giữ nguyên), `trace_dock.py` (`set_measurement`: lấy `measurement.trace`, LDF của network đầu tiên), `scheduler_dock.py`, `responder_dock.py`, `stats_dock.py` (`set_runtime(NetworkRuntime | None)` thay `set_session`; main window truyền runtime LIN đầu tiên), `connect_dialog.py` (không đổi giao diện; kết quả chuyển qua `config_from_request`)
- Test: các file trong `tests/gui/` sửa chỗ tạo session; thêm `tests/gui/test_main_window.py::test_one_network_failing_keeps_timer_running`

**Interfaces:**
- Consumes: `Measurement`, `NetworkRuntime`, `ConnectReport`, `config_from_request` (1.6); `save_config`/`load_config` chưa dùng ở GUI (giai đoạn 4).
- Produces: `MainWindow.measurement -> Measurement | None`; `MainWindow.set_measurement(m: Measurement | None) -> None` (đóng cái cũ như `set_session` hiện tại).

- [ ] **Step 1: Viết test hỏng**
  - `test_one_network_failing_keeps_timer_running` (Điểm review 5): Measurement có hai network ảo. Bus của network 1 ném lỗi khi đang chạy. Sau `window.drain()`, `window._timer.isActive()` vẫn đúng, thanh trạng thái có chữ `"Error"`, và network 2 vẫn RUNNING.
  - Sửa các test GUI cũ để tạo `Measurement` có một network thay vì `Session`.
- [ ] **Step 2:** Chạy `tests/gui`, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. Logic "dừng khi ERROR" trong `drain` của MainWindow chỉ còn áp dụng khi **mọi** network đều ERROR. Thanh trạng thái tạm hiện chuỗi của network đầu tiên, theo đúng định dạng cũ; nhãn cho từng network làm ở giai đoạn 4.
- [ ] **Step 4:** Chạy toàn bộ test cùng lint. Kỳ vọng mọi test pass.
- [ ] **Step 5:** Commit `GUI runs on Measurement (single network)`. Mở PR giai đoạn 1.

### Task 1.8: Thử lại trên phần cứng (Chi chạy)

- [ ] Cập nhật `docs/vn1611-thu-nghiem.md`, thêm mục "Giai đoạn 1": Connect với VN1611 LIN ở Master, chạy schedule từ LDF, bật Responder cho một frame, rồi Stop, Start, Disconnect. Kỳ vọng mọi thao tác giống bản trước, và sau Disconnect thì CANoe mở được channel. Commit cùng PR giai đoạn 1. Chi chạy xong mới merge.

---

## Giai đoạn 2–6: lộ trình (mỗi giai đoạn có kế hoạch chi tiết riêng)

| Giai đoạn | Task | File chính | Yêu cầu | Cổng |
| --- | --- | --- | --- | --- |
| **2. Database** | 2.1 `SignalDatabase` protocol, `FrameInfo`, `LdfDatabase` bọc LdfModel và codec · 2.2 `DbcDatabase` qua `cantools.database.load_file(strict=False)` (multiplex, value table, FD, extended) · 2.3 `MergedDatabase` gộp theo (id, extended), cảnh báo trùng, file đứng trước thắng · 2.4 Measurement và trace_presenter decode qua `MergedDatabase`; thêm cantools vào phụ thuộc và wheel | `bm_core/db/{__init__,ldf_db,dbc,merge}.py` | DB-01..07, NFR-20 | DBC mẫu trong `samples/` decode khớp giá trị tham chiếu viết tay; LIN không đổi hành vi |
| **3. CAN** | 3.1 `CanConfig`, `CanBus(Bus[CanConfig])` với `send(CanTx)`, `capabilities.can_transmit` · 3.2 `CyclicSender` (deadline tuyệt đối, `Clock`, sửa data khi đang chạy) · 3.3 `VirtualCanBus` trên python-can `virtual`, chạy chung contract test · 3.4 `VectorCanBus` bọc `can.interfaces.vector.VectorBus` (`app_name=None`, tra global channel index từ `channel_id`, đóng và báo lỗi khi `permission_mask` thiếu, Stop gọi `xlDeactivateChannel`, timestamp quy về "µs kể từ start") · 3.5 Scan Vector trả về cả channel CAN (`XL_BUS_COMPATIBLE_CAN`, bit FD); `VectorXlBus` bỏ `reset_clock=True` · 3.6 python-can, cantools và deps vào `requirements*.txt` và `download_packages.bat`, kiểm tra `setup.bat` · 3.7 Script đo `tools/load_probe.py` (jitter LIN, số event mất) | `bm_core/can/{bus,cyclic}.py`, `bm_hw/virtual_can.py`, `bm_hw/vector/vector_can.py` | HW-11..16, CAN-01..05, CTX-04 (logic), NFR-13, NFR-14, NFR-21 | Contract test pass cho cả hai backend CAN; Chi chạy AT-02, AT-05 và đo sớm AT-10 trên phần cứng |
| **4. GUI nhiều network** | 4.1 Hộp thoại Network setup (danh sách, Add CAN/LIN, Remove, Duplicate, tham số, database, cảnh báo) thay Connect dialog · 4.2 Open/Save/Save as/Recent, dấu thay đổi chưa lưu · 4.3 Trace: cột Network có màu, định dạng ID CAN, Len, FD 64 byte, bộ lọc network, Fixed theo (network, id) · 4.4 View → New Trace window, lưu vào cấu hình · 4.5 Ô chọn network cho Scheduler, Responder, Signals & statistics; bus load CAN · 4.6 Thanh trạng thái theo network, bảng ConnectReport, phím F9/F10 | `bm_gui/network_setup.py`, `trace_dock.py`, `main_window.py`, các dock | NET-01..11, MEA-06, MEA-08, TR-12..18, TR-20, GUI-01..03, CFG-06..07 | AT-01, AT-04, AT-08, AT-12 |
| **5. CAN Send** | 5.1 Model bảng dòng gửi và lưu vào `CanSendRow` · 5.2 Dock: chọn network, bảng, Send, chu kỳ · 5.3 Bảng signal encode/decode hai chiều qua `DbcDatabase` · 5.4 Tắt dock khi listen-only | `bm_app/can_send.py`, `bm_gui/can_send_dock.py` | CTX-01..08 | AT-02, AT-03 |
| **6. Kiểm thử phần cứng** | Chạy AT-01..13 trên VN1610 + VN1611, sửa lỗi phát hiện, cập nhật `docs/vn1611-thu-nghiem.md` thành tài liệu thử nghiệm nhiều network | `docs/` | NFR-11..19 | Mọi AT đạt hoặc có issue được Chi chấp nhận |

**Việc mang sang từ review giai đoạn 1** (đưa vào kế hoạch chi tiết của giai đoạn tương ứng):

- Giai đoạn 3: Trace view hiện dựng lại toàn bộ mỗi tick khi ring đầy (0,9 s với 1 triệu hàng). Cần xử lý trước khi CAN làm đầy ring trong vài phút: dùng số thứ tự sẵn có, chỉ bỏ phần đầu đã bị ghi đè.
- Giai đoạn 3: `offset_us` lấy ngay lúc `bus.start`, không lấy trước `open`/`apply_all`. Bộ đếm slot FD không được tràn trường 32 bit.
- Giai đoạn 4: thứ tự giữa các lần drain. Event network 2 có thể tới muộn hơn một tick so với network 1. Giữ lại event mới hơn mốc nước (watermark) của các network đang chạy, thêm test qua nhiều lần drain. Hiện `ConnectReport.warnings` lên giao diện.

Thứ tự phụ thuộc: 0 → 1 → 2 → 3 → 4 → 5 → 6. Giai đoạn 2 và 3 không phụ thuộc nhau, có thể làm 3 trước nếu Chi muốn thử CAN trên phần cứng sớm. Giai đoạn 4 cần cả 2 và 3.
