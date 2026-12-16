# Bus Monitor nhiều network, giai đoạn 3: CAN (ảo và Vector)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Mục tiêu:** Network CAN connect, chạy, nhận và gửi frame (một lần hoặc theo chu kỳ) trên backend ảo và trên Vector. Network CAN chạy song song với LIN trong cùng một `Measurement`.

**Kiến trúc:**
- `CanBus(Bus[CanConfig, CanEvent])` trong `bm_core/can` có thêm `send(CanTx)`.
- `CyclicSender` dùng deadline tuyệt đối theo `Clock`, giống `Scheduler` LIN.
- Có hai backend:
  - `VirtualCanBus` dùng interface `virtual` của python-can.
  - `VectorCanBus` bọc `can.interfaces.vector.VectorBus` qua một lớp cổng nhỏ (`CanPort`), để test bằng cổng giả mà không cần phần cứng.
- `NetworkRuntime` có thêm phần CAN.
- Scan Vector trả về cả channel CAN.
- LIN bỏ `reset_clock`.
- Chưa có giao diện Network setup (giai đoạn 4). Vì vậy Chi thử trên phần cứng bằng script `tools/run_config.py`, chạy một file `.bmcfg` viết tay.

**Tech stack:** Python 3.12, python-can 4.6.1 (đã có từ giai đoạn 2), ctypes XL wrapper hiện có, pytest.

**Spec:**
- Design §5.3, §5.5, §5.6: `docs/superpowers/specs/2026-12-15-multi-network-design.md`
- Đặc tả: https://claude.ai/artifact/DobKFNJofAq1Y8eM416hE3. Mục HW-11..16, CAN-01..05, CTX-04 (phần logic), CTX-06, CTX-07, MEA-02, MEA-03, MEA-05, NFR-13, NFR-14.
- Lộ trình: dòng "3. CAN" trong `docs/superpowers/plans/2026-12-15-multi-network.md`, cùng các việc mang sang từ review giai đoạn 1.

## Ràng buộc chung

- Giữ mọi ràng buộc của kế hoạch tổng. Mỗi task là một commit trong một PR tách từ `main`. Chữ trên giao diện và thông báo lỗi bằng tiếng Anh.
- Baseline: 428 test pass (2026-12-16).
- `bm_core` không import `can`. Chỉ `bm_hw` được import python-can. Contract import-linter hiện có đã chặn việc này.
- Quy tắc Stop/Disconnect (Q5) áp dụng cho CAN:
  - Stop deactivate channel và dừng mọi frame chu kỳ. Port vẫn giữ.
  - Disconnect gọi `shutdown`, nhả port và driver kể cả khi bước trước lỗi.
- CAN không có init access thì báo lỗi và không mở (Q4, HW-14). Thông báo lỗi giữ đúng chữ trong design: `"<channel> is in use by another application (close CANoe or other tools that use this CAN channel, then connect again)"`.
- Thời gian event: µs tính từ lúc network Start, cùng gốc với LIN (§5.6). Sai số giữa hai thiết bị tới 1 ms là chấp nhận được (A4).
- Độ dài FD chỉ nhận 0–8, 12, 16, 20, 24, 32, 48, 64 (`CAN_FD_LENGTHS` đã có).

## Điểm cần review kỹ

1. **Gửi khi network listen-only, hoặc khi chưa Start.** `send` ném `BusError` với chữ dễ hiểu. `CyclicSender` không làm sập thread. Test ở Task 3.1 (`test_send_rejected_when_listen_only_or_not_running`) và Task 3.2 (`test_send_error_stops_only_that_row`).
2. **Sửa data của frame đang gửi theo chu kỳ.** Lần gửi kế tiếp dùng data mới. Chu kỳ không bị lệch pha và không trôi theo thời gian (CTX-04, CTX-06). Test ở Task 3.2: `test_update_data_takes_effect_next_cycle_without_phase_shift`.
3. **Stop rồi Start lại network CAN.** Frame chu kỳ dừng khi Stop và không tự chạy lại sau khi Start lại. Port vẫn được giữ suốt thời gian đó. Test ở Task 3.4: `test_stop_halts_cyclic_frames_and_keeps_port`.
4. **Hai network CAN ảo trên hai channel khác nhau.** Frame gửi trên network này không xuất hiện ở network kia, vì hai channel ảo không nối với nhau. Test ở Task 3.3: `test_virtual_channels_are_isolated`.
5. **Cổng Vector lỗi giữa chừng khi Disconnect.** Ví dụ `deactivate` ném lỗi: `shutdown` vẫn được gọi. Test ở Task 3.5: `test_close_shuts_down_even_if_deactivate_fails`.

---

### Task 3.1: `CanConfig`, `CanTx`, `CanBus`

**Files:**
- Create: `src/bm_core/can/__init__.py`, `src/bm_core/can/bus.py`
- Test: `tests/core/test_can_bus.py`

**Interfaces:**
- Consumes: `Bus[C, E]`, `BusError`, `BusCapabilities`, `CanEvent`, `CAN_FD_LENGTHS`, `MAX_CAN_STD_ID`, `MAX_CAN_EXT_ID`, `CanParams`.
- Produces:
  - `@dataclass(frozen=True, slots=True) class CanConfig`. Các trường: `channel: str`, `bitrate: int = 500_000`, `fd: bool = False`, `data_bitrate: int | None = None`, `sample_point: float | None = None`, `listen_only: bool = False`. Có `classmethod from_params(channel: str, params: CanParams) -> CanConfig`.
  - `@dataclass(frozen=True, slots=True) class CanTx`. Các trường: `can_id: int`, `data: bytes = b""`, `extended: bool = False`, `fd: bool = False`, `brs: bool = False`, `remote: bool = False`.
    - Kiểm tra giống `CanEvent`: id theo 11 hoặc 29 bit, độ dài FD hợp lệ, CAN cổ điển tối đa 8 byte.
    - `brs` chỉ được đặt khi có `fd`. `remote` không đi cùng `fd`.
  - `class CanBus(Bus[CanConfig, CanEvent])`:
    - `kind = BusKind.CAN`;
    - `send(tx: CanTx) -> None` yêu cầu trạng thái RUNNING;
    - ném `BusError("<channel>: listen-only, sending is off")` khi `config.listen_only`;
    - ném `BusError` khi frame FD mà config không bật FD;
    - phương thức trừu tượng `_do_send(tx)`;
    - property `can_transmit: bool`, bằng `not config.listen_only` khi đang mở.

**Các bước:**
- [ ] **Step 1: Viết test.** Dùng một `_FakeCan(CanBus)` trong file test, ghi lại các `tx`.
  - `test_can_tx_validation`: id `0x800` không extended thì lỗi. FD 9 byte thì lỗi. FD 12 byte thì hợp lệ. `brs=True` mà không FD thì lỗi.
  - `test_config_from_params`: dùng `CanParams(500_000, True, 2_000_000, listen_only=True)`. Phải ra đúng các trường.
  - `test_send_rejected_when_listen_only_or_not_running` (điểm review 1): ở trạng thái OPEN, `send` ném lỗi. Với listen-only, `send` khi RUNNING ném lỗi có chữ `"listen-only"`. Frame FD trên config không FD bị từ chối.
  - `test_can_bus_kind`: `kind is BusKind.CAN`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add CanBus, CanConfig and CanTx`.

### Task 3.2: `CyclicSender`

**Files:**
- Create: `src/bm_core/can/cyclic.py`
- Test: `tests/core/test_cyclic.py`

**Interfaces:**
- Consumes: `CanBus.send`, `CanTx`, `Clock` / `FakeClock`, `JitterStats` (dùng lại từ `bm_core.scheduler`).
- Produces: `class CyclicSender` với các thành phần sau.
  - `__init__(send: Callable[[CanTx], None], clock: Clock, on_error: Callable[[int, Exception], None] | None = None)`.
  - `add(tx: CanTx, period_ms: float) -> int`: trả về handle. Kỳ hạn hợp lệ từ 1 đến 10 000 ms (CTX-04).
  - `update(handle: int, tx: CanTx) -> None`: có hiệu lực ở lần gửi kế tiếp (CTX-06).
  - `set_enabled(handle, on)`, `remove(handle)`, `start()`, `stop()`, `stop_all()`.
  - `stats(handle) -> JitterStats`.
  - Hành vi:
    - Thread chỉ chạy khi có ít nhất một dòng đang bật.
    - Mỗi dòng có deadline tuyệt đối `t0 + n * period`. Nếu trễ hơn một chu kỳ thì nhảy lưới như `Scheduler` và tăng `resyncs`.
    - Một dòng `send` lỗi thì dòng đó tự tắt và gọi `on_error(handle, exc)`. Các dòng khác vẫn chạy.

**Các bước:**
- [ ] **Step 1: Viết test.** Dùng `FakeClock` và chạy từng bước bằng `_run_until(t)`, giống `test_scheduler.py`.
  - `test_period_is_absolute_and_does_not_drift`: chu kỳ 10 ms trong 1 s ảo. Có đúng 100 lần gửi, thời điểm thứ n là `n*0.010` với sai số 1e-9.
  - `test_update_data_takes_effect_next_cycle_without_phase_shift` (điểm review 2): đổi data ở `t=0.0251`. Lần gửi ở `0.030` mang data mới, lần ở `0.020` mang data cũ. Thời điểm vẫn nằm trên lưới 10 ms.
  - `test_two_rows_with_different_periods`: 10 ms và 25 ms trong 100 ms. Có 10 và 4 lần gửi, và lần gửi được xếp theo thời điểm.
  - `test_send_error_stops_only_that_row`: một dòng ném lỗi. `on_error` được gọi với handle của dòng đó, dòng còn lại vẫn gửi.
  - `test_period_range`: `add(tx, 0.5)` và `add(tx, 10_001)` ném `ValueError`.
  - `test_stop_all_stops_sending`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. Dùng một heap theo deadline. Gọi `clock.sleep_until(next)` ngoài lock, và lấy dòng ra khỏi heap trong lock.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add CyclicSender for periodic CAN frames`.

### Task 3.3: `VirtualCanBus` và backend ảo 2 CAN + 2 LIN

**Files:**
- Create: `src/bm_hw/virtual_can.py`
- Modify: `src/bm_app/registry.py`, `tests/hw/test_bus_contract.py`
- Test: `tests/hw/test_virtual_can.py`

**Interfaces:**
- Consumes: Task 3.1.
- Produces:
  - `class VirtualCanBus(CanBus)` với `__init__(channel_id: str = "vcan-0")`. Bus dùng `can.Bus(interface="virtual", channel=f"bm-{channel_id}", receive_own_messages=True)`.
    - Frame do mình gửi được echo lại với `Direction.TX` (CAN-03).
    - `t_us = (msg.timestamp - start_wall) * 1e6`.
    - `_do_open` tạo bus python-can. `_do_start` ghi `start_wall`. `_do_stop` chỉ dừng nhận, event đến lúc đã Stop bị bỏ. `_do_close` gọi `shutdown`.
  - Registry:
    - `register_can_backend(name, factory: Callable[[str | None], CanBus])`.
    - `create_bus_for_network` tạo CAN bus theo `net.channel.backend`.
    - Backend `simulated` liệt kê đủ 4 channel (HW-12):
      - `virtual-0` và `virtual-1` là LIN;
      - `vcan-0` và `vcan-1` là CAN, `fd_capable=True`.
    - `bus_kinds` đặt đúng theo loại channel. `device_key` là `"Virtual"`.
  - Factory LIN `simulated` nhận `channel_id` nhưng vẫn tạo `SimulatedBus` như cũ.

**Các bước:**
- [ ] **Step 1: Viết test**
  - Thêm `VirtualCanBus` vào các test contract chung trong `test_bus_contract.py`: lifecycle, sai thứ tự, idempotent, context manager, đọc khi đóng, thời gian bắt đầu gần 0. Test riêng cho LIN chỉ chạy với bus LIN.
  - `test_sent_frame_comes_back_as_tx`: gửi FD 64 byte có BRS. Event nhận lại có `fd`, `brs` và đúng data, kèm `Direction.TX`.
  - `test_virtual_channels_are_isolated` (điểm review 4): gửi trên `vcan-0`, đọc trên `vcan-1`. Kết quả rỗng.
  - `test_simulated_scan_lists_two_can_two_lin`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add VirtualCanBus; simulated backend has two CAN and two LIN channels`.

### Task 3.4: CAN trong `NetworkRuntime` và `Measurement`

**Files:**
- Modify: `src/bm_app/measurement.py`, `src/bm_gui/connect_dialog.py`
- Test: `tests/app/test_measurement.py`, `tests/gui/test_main_window.py`

**Interfaces:**
- Consumes: Task 3.1–3.3.
- Produces:
  - `NetworkRuntime.config` có kiểu `LinConfig | CanConfig | None`. Network CAN có `config = CanConfig.from_params(channel_id, params)`.
  - `NetworkRuntime.cyclic: CyclicSender | None`. Chỉ có ở network CAN, nên chỉ cần xét `None`.
  - `NetworkRuntime.send(tx: CanTx) -> None` gửi một frame. Lỗi được ném ra cho người gọi.
  - Stop gọi `cyclic.stop_all()` trước khi stop bus (MEA-03).
  - Lỗi `send` trong chu kỳ chỉ tắt dòng đó. Nếu lỗi là `BusError` do bus hỏng, `_on_failure` của network được gọi.
  - Mang sang từ review giai đoạn 1: `offset_us` được lấy ngay lúc `bus.start()` của từng network, không lấy trước `open`/`apply_all`. Cách làm: `NetworkRuntime.start(t0_ns: int, clock_ns)` tự tính offset.
  - Connect dialog (một network LIN, cho tới giai đoạn 4) chỉ liệt kê channel có `BusKind.LIN`.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_can_and_lin_networks_run_together`: `Measurement` gồm LIN trên `virtual-0` và CAN trên `vcan-0`, dùng factory thật `create_bus_for_network`.
    - Connect, Start, rồi `runtime(2).send(CanTx(0x1A0, bytes(8)))`.
    - `drain` có `CanEvent` mang `network == 2` và `direction is TX`.
    - Có cả `LinEvent` của network 1.
    - Mọi `t_us` đều không giảm.
  - `test_stop_halts_cyclic_frames_and_keeps_port` (điểm review 3):
    - Bật một dòng cyclic 5 ms. Stop, chờ 50 ms rồi drain: không có frame mới.
    - Bus vẫn ở trạng thái OPEN.
    - Start lại: không có frame cyclic nào cho tới khi gọi `set_enabled(handle, True)`.
  - `test_listen_only_network_cannot_send`: `CanParams(listen_only=True)`. `runtime.send` ném `BusError`.
  - `test_offset_taken_at_bus_start`: dùng `clock_ns` giả tăng 5 ms sau mỗi lần gọi. `offset_us` phải khớp với lần gọi ngay trước `bus.start` của từng network.
  - GUI: `test_connect_dialog_lists_only_lin_channels`, kiểm bằng `ScanResult` có cả `vcan-0`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt. `registry.create_bus_for_network` bỏ lỗi "not supported yet" cho CAN.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass. Kiểm thêm: GUI vẫn hiện đúng một network LIN khi Connect bằng hộp thoại cũ.
- [ ] **Step 5:** Commit `Measurement runs CAN networks: send, cyclic frames, offset at bus start`.

### Task 3.5: `VectorCanBus` qua python-can

**Files:**
- Create: `src/bm_hw/vector/vector_can.py`
- Test: `tests/hw/test_vector_can.py` (cổng giả), `tests/hw/test_vector_can_hil.py` (`@pytest.mark.hil`)

**Interfaces:**
- Consumes: Task 3.1, `XlChannelInfo` (để tra global channel index từ `channel_id`).
- Produces:
  - `class CanPort(Protocol)`:
    - `has_init_access: bool`;
    - `recv(timeout_s: float) -> can.Message | None`;
    - `send(msg: can.Message) -> None`;
    - `activate()`, `deactivate()`, `shutdown()`;
    - `request_chip_state()`;
    - `take_state_events() -> list[tuple[float, CanEventKind]]`, trả về sự kiện chip state đã nhận kèm timestamp kiểu python-can.
  - `class VectorCanBus(CanBus)` với `__init__(channel_id: str, *, open_port: Callable[[int, CanConfig], CanPort] | None = None, channels: Callable[[], list[XlChannelInfo]] | None = None)`.
  - Lớp cổng thật `_VectorPort` là subclass của `can.interfaces.vector.VectorBus`, mở bằng `app_name=None`, `channel=<global index>` và `receive_own_messages=True`:
    - Timing:
      - CAN cổ điển dùng `bitrate`. Nếu có `sample_point` thì dùng `can.BitTiming.from_sample_point(16_000_000, bitrate, sp*100)`.
      - FD dùng `can.BitTimingFd.from_sample_point(80_000_000, bitrate, sp*100 hoặc 80.0, data_bitrate, sp*100 hoặc 80.0)`.
    - `listen_only` truyền thẳng vào.
    - `has_init_access` tính bằng `bool(self.permission_mask & self.mask)`.
    - `deactivate` và `activate` gọi thẳng `xlDeactivateChannel` / `xlActivateChannel(port, mask, XL_BUS_TYPE_CAN, 0)`. python-can activate channel ngay khi mở, nên `_do_open` deactivate ngay để giữ đúng trạng thái "Connected nhưng chưa chạy".
    - `handle_can_event` và `handle_canfd_event` đổi `XL_CHIP_STATE` / `XL_CAN_EV_TAG_CHIP_STATE` thành kind:
      - `busStatus` có `XL_CHIPSTAT_BUSOFF` thì ra `BUS_OFF`;
      - có `ERROR_PASSIVE` thì ra `ERROR_PASSIVE`;
      - có `ERROR_ACTIVE` thì ra `ERROR_ACTIVE`.
    - `request_chip_state` gọi `xlCanRequestChipState`.
  - Hành vi của `VectorCanBus`:
    - Mở:
      - không có init access thì đóng cổng và ném `BusError` với chữ ở Ràng buộc chung;
      - không tìm thấy channel thì báo `"Vector: channel <id> not found"`.
    - Start: activate, ghi `start_wall = time.time()`.
    - Stop: deactivate, giữ cổng.
    - Close: deactivate (bỏ qua lỗi) rồi `shutdown()`, luôn chạy.
    - Đổi `can.Message` sang `CanEvent`:
      - `is_error_frame` ra `ERROR_FRAME`;
      - `is_rx=False` ra `Direction.TX`;
      - giữ `is_fd`, `bitrate_switch`, `error_state_indicator`, `is_remote_frame`, `is_extended_id`.
    - Thời gian: `t_us = (timestamp - start_wall) * 1e6`.
    - Khi đang chạy, cứ mỗi 500 ms gọi `request_chip_state` một lần. Việc này nằm trong `_do_read_events`, giới hạn theo thời gian. Cần xác nhận trên phần cứng.

**Các bước:**
- [ ] **Step 1: Viết test với `FakePort`.** `FakePort` ghi lại các lệnh gọi, có hàng đợi message và có cờ `has_init_access`.
  - `test_no_init_access_fails_and_releases`: `BusError` có chữ `"in use by another application"` và tên channel. `shutdown` đã được gọi.
  - `test_open_leaves_channel_inactive_until_start`: lần lượt có các lệnh `deactivate` (sau open), `activate` (khi Start), `deactivate` (khi Stop). `shutdown` chưa được gọi.
  - `test_close_shuts_down_even_if_deactivate_fails` (điểm review 5).
  - `test_message_conversion`: kiểm các loại sau:
    - FD có BRS và ESI;
    - extended;
    - remote;
    - error frame ra `ERROR_FRAME`;
    - TX echo;
    - timestamp tương đối.
  - `test_chip_state_events_become_can_events`: `BUS_OFF` và `ERROR_PASSIVE` xuất hiện trong `read_events`.
  - `test_channel_id_maps_to_global_index`: `channels()` trả về hai channel. `open_port` nhận đúng `index` của channel có `channel_id` khớp.
  - HIL (`-m hil`, Chi chạy trên VN1610/VN1611):
    - mở và đóng 3 lần;
    - nối VN1610 CAN1 với VN1611 CAN, gửi 100 frame và nhận đủ;
    - trong lúc CANoe giữ channel thì báo "in use".
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test (không gồm hil) và lint, kỳ vọng pass.
- [ ] **Step 5:** Commit `Add VectorCanBus over python-can with init-access check and Stop/Disconnect rules`.

### Task 3.6: Scan Vector có CAN, đăng ký backend, LIN bỏ `reset_clock`

**Files:**
- Modify: `src/bm_hw/vector/xlapi.py`, `src/bm_hw/vector/fake.py`, `src/bm_hw/vector/bus.py`, `src/bm_app/registry.py`
- Test: `tests/hw/test_vector_bus.py`, `tests/app/test_registry.py`

**Interfaces:**
- Produces:
  - `XlChannelInfo` thêm `can_capable: bool` (`channelBusCapabilities & XL_BUS_COMPATIBLE_CAN`) và `fd_capable: bool` (`channelCapabilities & XL_CHANNEL_FLAG_CANFD_ISO_SUPPORT`, giá trị `0x80000000`).
  - `channel_infos(api)` trả mọi channel có LIN hoặc CAN, với `bus_kinds` đúng loại. Channel chỉ có CAN thì `roles=()`.
  - `XlApi.get_sync_time(port) -> int` (ns), cả bản thật lẫn bản giả.
  - `VectorXlBus._do_start` gọi `activate_channel(..., reset_clock=False)`, rồi lấy `t_dev0 = get_sync_time(port)`. Event có `t_us = (t_ns - t_dev0) // 1000`.
  - Registry `vector` có thêm CAN factory: `lambda channel_id: VectorCanBus(channel_id, channels=lambda: _vector_channel_list())`.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_scan_lists_can_and_lin_channels`: `FakeXlApi` có một channel LIN, một channel CAN FD và một channel CAN thường. Kiểm `bus_kinds` và `fd_capable` của từng channel.
  - `test_lin_start_does_not_reset_the_device_clock`: `FakeXlApi` ghi lại `reset_clock=False`. Đồng hồ giả của thiết bị đang ở 5 s, event ở 5,002 s cho ra `t_us == 2000`.
  - `test_registry_creates_vector_can_bus`: không mở thật, chỉ kiểm kiểu bus.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Vector scan lists CAN channels; LIN keeps the device clock running`.

### Task 3.7: Trace chịu được tải CAN (mang sang từ review giai đoạn 1)

**Files:**
- Modify: `src/bm_core/trace_store.py`, `src/bm_gui/trace_models.py`
- Test: `tests/core/test_trace_store.py`, `tests/gui/test_trace_dock.py`

**Interfaces:**
- Produces:
  - `TraceView.drop_overwritten() -> int`: bỏ phần đầu của view đã bị ring ghi đè và trả về số hàng đã bỏ. View vẫn giữ số thứ tự.
  - `ScrollModel.refresh` khi ring quay vòng: gọi `beginRemoveRows` cho phần đã bỏ, rồi chèn phần mới. Không dựng lại toàn bộ view.
  - Slot FD lưu theo modulo 2^32 và so sánh theo modulo, nên không tràn trường `I`.

**Các bước:**
- [ ] **Step 1: Viết test**
  - `test_view_drop_overwritten_keeps_remaining_rows`.
  - `test_fd_slot_counter_wraps`: đặt bộ đếm nội bộ gần `2**32`, thêm 5 frame FD. Data phải đúng, không có `struct.error`.
  - GUI: `test_full_ring_refresh_is_incremental`: `capacity=1000`. Thêm 5000 event theo lô 100. Model không gọi `beginResetModel` sau lần đầu (đếm bằng signal `modelReset`), và `rowCount` luôn bằng 1000.
  - Đo: ring đầy 1 triệu hàng, refresh một lô 2000 event. Ghi số đo vào commit message, không assert.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL.
- [ ] **Step 3:** Cài đặt.
- [ ] **Step 4:** Chạy toàn bộ test, kỳ vọng pass.
- [ ] **Step 5:** Commit `Trace keeps up with a full ring: incremental drop, FD slot wrap`.

### Task 3.8: Chạy thử trên phần cứng: `tools/run_config.py` và tài liệu

**Files:**
- Create: `tools/run_config.py`, `samples/bench_vn1610_vn1611.bmcfg`
- Modify: `docs/vn1611-thu-nghiem.md`

**Interfaces:**
- Consumes: `load_config`, `Measurement`, `CyclicSender.stats`, `Scheduler.stats`.
- Produces: lệnh `python tools/run_config.py <file.bmcfg> [--seconds N] [--schedule NAME]` chạy không cần giao diện. Lệnh này:
  - connect, in `ConnectReport`, rồi start;
  - LIN chạy schedule được chọn;
  - CAN bật các dòng `can_send` có `enabled` và `cycle_ms > 0`;
  - mỗi giây in một dòng cho mỗi network: số frame Rx/Tx, số lỗi và trạng thái;
  - khi kết thúc in:
    - jitter LIN p50/p99/max (NFR-13);
    - độ lệch chu kỳ CAN trung bình/p99 (NFR-14);
    - số event đã drain của mỗi network;
  - Stop rồi Disconnect, kể cả khi bấm Ctrl+C.

**Các bước:**
- [ ] **Step 1:** Viết test `tests/app/test_run_config.py`. Chạy `main([path, "--seconds", "0.3"])` trên một `.bmcfg` dùng backend ảo (1 LIN và 1 CAN có một dòng 10 ms). Exit code 0, và output có `"LIN1"`, `"CAN1"` và `"p99"`.
- [ ] **Step 2:** Chạy, kỳ vọng FAIL. Cài đặt, chạy lại, kỳ vọng pass.
- [ ] **Step 3:** Thêm `samples/bench_vn1610_vn1611.bmcfg`:
  - `Body_CAN` 500k trên VN1610 CAN1, có một dòng 10 ms `0x1A0`;
  - `Echo_CAN` trên VN1611 CAN;
  - `Seat_LIN` Master 19200 trên VN1611 LIN;
  - channel id để dạng `hw_type:hw_index:hw_channel`, ghi chú cách lấy bằng `tools/vn1611_probe.py`.
- [ ] **Step 4:** Thêm mục "Giai đoạn 3" vào `docs/vn1611-thu-nghiem.md`, gồm:
  - cách lấy channel id;
  - AT-02 bản script: hai CAN nối nhau, gửi chu kỳ 10 ms, nhận đủ;
  - AT-05: CANoe giữ VN1610 CAN1, rồi chạy script. Body_CAN báo "in use", Seat_LIN vẫn chạy;
  - đo sớm AT-10 trong 10 phút và gửi lại kết quả p99;
  - chạy `pytest -m hil`.
- [ ] **Step 5:** Commit `tools/run_config.py for hardware runs; phase 3 HW test steps`.

---

## Kiểm tra cuối giai đoạn

- `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -q -m "not hil"`: mọi test pass, nhiều hơn 428.
- Lint sạch, import-linter giữ 5 contract.
- Cổng của lộ trình: contract test pass cho cả hai backend CAN (ảo, và Vector với cổng giả). Chi chạy AT-02 và AT-05 bản script, và đo sớm AT-10 trên phần cứng.

## Ghi chú cho giai đoạn 4

Review giai đoạn 1 đề nghị giữ lại event chờ mốc nước (watermark) để Trace sắp đúng thứ tự giữa các network. Design §5.6 lại chọn **không** giữ lại event. Giai đoạn 4 cần quyết định lại khi đã có số đo độ trễ thật từ Task 3.8.
