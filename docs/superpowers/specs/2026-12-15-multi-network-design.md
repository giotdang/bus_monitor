# Design: Bus monitor nhiều network (CAN + LIN)

Ngày: 2026-12-15 · Trạng thái: chờ Chi duyệt · Phạm vi: thiết kế, chưa code

## 1. Mục đích

Hiện tại app chỉ monitor được **một** bus LIN. Chi muốn dùng app thay CANoe trên bàn test có ECU nói cả CAN lẫn LIN. Muốn vậy, app phải:

- quản lý một **danh sách network**, thêm hoặc xóa được như *Simulation Setup* của CANoe;
- chạy **CAN và LIN cùng lúc**;
- gắn mỗi network vào **một channel vật lý**, ví dụ `Body_CAN` vào VN1610 CAN ch1, `Seat_LIN` vào VN1611 LIN ch0;
- gắn mỗi network với **một hoặc nhiều file DBC/LDF** để decode signal.

Coi là thành công khi Chi mở một file cấu hình, bấm Start, rồi thấy trong cùng một Trace các frame CAN và LIN đã decode, xếp đúng thứ tự thời gian. Từ đó Chi gửi được frame CAN và chạy được schedule LIN như hiện nay.

## 2. Mục tiêu, ngoài phạm vi, điều không được xảy ra

**Mục tiêu**

- G1. Thêm, xóa, sửa và đổi tên network trong một hộp thoại *Network setup*.
- G2. Mỗi network có một loại (CAN hoặc LIN), một channel, thông số bus và 0..n file database.
- G3. Network LIN giữ đủ chức năng hiện có: Master/Slave, Scheduler, Responder, Signals & statistics.
- G4. Network CAN theo mức (b) Chi đã chọn: monitor, decode theo DBC, gửi frame thủ công hoặc theo chu kỳ (giống Interactive Generator), hỗ trợ CAN FD.
- G5. Có một Trace chung cho mọi network (thêm cột *Network* và bộ lọc theo network). Chi mở thêm được các cửa sổ Trace lọc sẵn theo network (option 3 Chi đã chọn).
- G6. Cấu hình network lưu được thành file và mở lại được.
- G7. Scan hardware liệt kê cả channel CAN lẫn LIN, nhóm theo thiết bị.

**Ngoài phạm vi đợt này**

- Mô phỏng node CAN theo DBC (mức c), tức là tự gửi mọi frame của một ECU.
- Ghi log ra file (ASC/BLF). Hiện app chưa có writer; thiết kế chỉ chừa chỗ (xem 5.10).
- Đồng bộ đồng hồ phần cứng giữa nhiều thiết bị Vector bằng cáp sync.
- Backend PEAK/Kvaser. python-can mở đường cho việc này, nhưng chưa làm.
- Gateway giữa các network, và kịch bản tự động kiểu CAPL.

**Điều không được xảy ra** (vẫn "chạy" nhưng coi là hỏng)

- Một network lỗi làm dừng các network khác. Ví dụ rút VN1610 ra mà VN1611 cũng ngừng.
- Bus CAN tải cao làm trace LIN mất event, hoặc làm LIN Master gửi header trễ thấy rõ.
- Trace chung xếp sai thứ tự thời gian giữa hai thiết bị.
- Phá quy tắc channel đã có: **Stop** chỉ dừng monitor và app vẫn giữ channel, chỉ **Disconnect** mới nhả channel.
- Người đang dùng một bus LIN như hiện nay phải thao tác phức tạp hơn trước.

## 3. Ràng buộc

- Python 3.12 và PySide6-Essentials. Cài offline từ `packages\` bằng `setup.bat`, nên mọi phụ thuộc mới phải có wheel Windows và được ghim trong `requirements*.txt`.
- Chữ trên giao diện bằng tiếng Anh. Tài liệu và trao đổi bằng tiếng Việt.
- Phân tầng `gui → app → hw → core` được import-linter kiểm tra. `core` không dùng Qt hay ctypes, `app` không dùng Qt.
- Vector XL: mỗi channel LIN chỉ một app được dùng. Channel CAN thì app khác vẫn nghe được khi không có *init access*.
- VN1611 có 1 CAN (FD) và 1 LIN. VN1610 có 2 CAN (FD). Một thiết bị có thể chứa cả network CAN lẫn LIN.
- Mỗi thiết bị Vector có đồng hồ riêng.
- Chi tự review và merge PR trên GitHub. Không dùng stacked PR: mỗi PR tách từ `main` mới nhất.

## 4. Các hướng đã cân nhắc

| Hướng | Mô tả | Được | Mất |
| --- | --- | --- | --- |
| **1. Lõi trung lập, CAN dùng python-can** (Chi chọn) | `Bus`/`BusEvent` dùng chung. LIN giữ wrapper ctypes hiện có. CAN dùng backend Vector của python-can. DBC đọc bằng cantools. | Ít code phần cứng mới. python-can đã ổn định với CAN FD trên VN16xx. Có sẵn bus ảo để test, và dễ thêm PEAK/Kvaser sau này. | Thêm phụ thuộc và wheel offline. Hai đường code cùng gọi `vxlapi64.dll`. |
| 2. Lõi trung lập, tự viết ctypes cho CAN | Mở rộng `xlapi.py` để dùng thêm `xlCanFdSetConfiguration`, `xlCanTransmitEx`, `xlCanReceive`. | Một đường code duy nhất tới DLL, kiểm soát hoàn toàn. | Thêm nhiều prototype chưa kiểm chứng. Phải tự viết bus ảo CAN. Tốn nhiều thời gian thử trên phần cứng. |
| 3. Giữ nguyên LIN, thêm khối CAN song song | Chỉ gộp ở GUI. | Ít phải sửa code cũ. | Trace, decode và thống kê viết hai lần. Trace chung khó làm gọn. |

Chi chọn **hướng 1** ngày 2026-12-15.

## 5. Thiết kế

### 5.1 Khái niệm

- **Network**: một bus logic do người dùng đặt tên. Gồm loại, channel, thông số bus và danh sách file database.
- **Channel**: một cổng vật lý mà Scan hardware tìm thấy (`ChannelInfo`). Mỗi channel gắn được vào tối đa một network.
- **Measurement**: lần chạy của toàn bộ cấu hình. Measurement giữ một `NetworkRuntime` cho mỗi network, cùng với Trace chung.
- **Configuration file**: file JSON đuôi `.bmcfg`, lưu danh sách network, file database và trạng thái các dock.

Định nghĩa network (lõi, frozen dataclass):

```python
class BusKind(Enum): CAN = "CAN"; LIN = "LIN"

@dataclass(frozen=True)
class NetworkDef:
    id: int                      # số nội bộ, ổn định trong file; Trace lưu số này (1 byte)
    name: str                    # duy nhất trong cấu hình, ví dụ "Body_CAN"
    kind: BusKind
    channel: ChannelRef | None   # (backend, channel_id), None = chưa gắn channel
    params: LinParams | CanParams
    databases: tuple[str, ...]   # đường dẫn DBC/LDF, tương đối so với file cấu hình nếu được
    enabled: bool = True         # tắt tạm thời mà không phải xóa network

@dataclass(frozen=True)
class LinParams: role: Role; baudrate: int = 19200; version: LinVersion = V2_2
@dataclass(frozen=True)
class CanParams:
    bitrate: int = 500_000
    fd: bool = False
    data_bitrate: int | None = None   # bắt buộc khi fd=True
    listen_only: bool = False
    sample_point: float | None = None # None = mặc định của driver
```

Ràng buộc kiểm tra khi lưu và khi Start:

- tên network không trùng nhau;
- mỗi channel chỉ gắn vào một network;
- loại channel khớp với loại network;
- `fd` chỉ bật được trên channel hỗ trợ FD;
- network có `enabled=False` thì bỏ qua.

### 5.2 Kiến trúc và package

Giữ bốn tầng như hiện nay. Đổi tên package cho đúng nội dung mới: `lin_core → bm_core`, `lin_hw → bm_hw`, `lin_app → bm_app`, `lin_gui → bm_gui` (*bm* = bus monitor). Việc đổi tên làm trong một PR riêng chỉ gồm `git mv` và sửa import, trước mọi thay đổi khác. *(Quyết định của Claude. Nếu Chi muốn giữ tên cũ thì bỏ bước này, thiết kế không đổi gì khác.)*

```
bm_core/
  types.py          BusKind, BusEvent (gốc), LinEvent, CanEvent, NetworkDef…
  bus.py            Bus (gốc: open/start/stop/close/read_events/now_us), BusState, ChannelInfo
  lin/              LinBus, protocol, scheduler, responder, stats (code LIN hiện có chuyển vào)
  can/              CanBus, CanFrameSpec, CyclicSender (logic gửi theo chu kỳ, không phụ thuộc phần cứng)
  db/               SignalDatabase (protocol), ldf/ (hiện có), dbc.py (cantools), merge.py
  trace_store.py    store chung, thêm cột network
  config.py         MeasurementConfig, đọc/ghi .bmcfg, chuyển project v1 sang
bm_hw/
  simulated.py      SimulatedLinBus (hiện có)
  virtual_can.py    VirtualCanBus trên python-can interface "virtual"
  vector/           xlapi.py + VectorLinBus (hiện có), vector_can.py (python-can VectorBus)
bm_app/
  measurement.py    Measurement, NetworkRuntime
  dispatcher.py     một dispatcher cho mỗi network (giữ nguyên ý tưởng)
  registry.py       scan theo loại bus, create_bus(network)
  trace_presenter.py  thêm network, decode qua SignalDatabase
bm_gui/
  network_setup.py  hộp thoại Network setup (thay Connect dialog)
  trace_dock.py     thêm cột Network, bộ lọc network, mở thêm Trace
  can_send_dock.py  dock gửi frame CAN mới
  scheduler/responder/stats dock: thêm ô chọn network
```

Thêm vào import-linter: `bm_core` không được import `can` (python-can) hay `cantools`. Riêng `bm_core.db.dbc` được import `cantools`, vì cantools là Python thuần và chỉ dùng để parse. Chỉ `bm_hw` được import `can`.

### 5.3 Kiểu event và lớp bus

`BusEvent` là gốc chung. Mọi event có `network: int` (gắn vào khi dispatcher nhận) và `t_us: int` theo **đồng hồ chung của measurement** (5.6).

```python
@dataclass(frozen=True, slots=True)
class CanEvent:
    t_us: int
    kind: CanEventKind      # FRAME, ERROR_FRAME, BUS_OFF, ERROR_PASSIVE, ERROR_ACTIVE, TX_ERROR, MARKER
    network: int = 0
    can_id: int = 0
    extended: bool = False
    remote: bool = False
    fd: bool = False
    brs: bool = False
    esi: bool = False
    data: bytes = b""       # 0..8, FD 0..64
    direction: Direction = Direction.RX
```

`LinEvent` giữ nguyên các trường hiện có và thêm `network`. Trace và giao diện xử lý một hợp `LinEvent | CanEvent`, phân biệt theo kiểu.

`Bus` (gốc) giữ vòng đời và các kiểm tra trạng thái hiện có của `LinBus`: open, start, stop, close, `close` luôn nhả channel, read_events, now_us. `LinBus(Bus)` giữ phần traffic LIN như hiện nay. `CanBus(Bus)` thêm:

```python
def send(self, frame: CanTx) -> None           # một lần, không chặn
def set_filters(self, filters) -> None          # tùy chọn, mặc định nhận hết
capabilities: can_transmit (False khi listen_only, và khi không có init access nếu Q1 chọn b), fd
```

Gửi theo chu kỳ **không** dùng `send_periodic` của python-can. Thay vào đó có `CyclicSender` trong `bm_core/can`: một thread, deadline tuyệt đối giống `Scheduler` LIN, dùng lại `Clock`. Lý do: cách này chạy giống nhau trên mọi backend, test được bằng clock giả, và sửa data của một frame đang chạy chu kỳ không cần dừng nó.

### 5.4 Database và decode

Một protocol chung cho LDF và DBC:

```python
class SignalDatabase(Protocol):
    source: str                                   # đường dẫn file
    def frame_for(self, ev: BusEvent) -> FrameInfo | None   # tên frame, độ dài, sender
    def decode(self, ev: BusEvent) -> list[DecodedSignal]
    def frames(self) -> Iterable[FrameInfo]       # cho dock gửi và Signals
```

- **LDF** bọc `LdfModel` và codec hiện có, không đổi logic.
- **DBC** bọc `cantools.database.load_file(strict=False)`. Hỗ trợ multiplexed signal, value table (hiện chữ như LDF logical value), CAN FD frame và extended ID.
- **Nhiều file trên một network** được gộp thành `MergedDatabase`. Khóa là (id, extended) cho CAN và frame id cho LIN. Nếu hai file định nghĩa cùng khóa, cấu hình vẫn mở được nhưng báo **cảnh báo** trong Network setup, ghi rõ hai file và ID trùng; file đứng trước trong danh sách thắng. Mình chọn cảnh báo thay vì lỗi vì DBC chồng nhau rất hay gặp trong thực tế. *(Quyết định của Claude.)*
- Với LIN, các chức năng cần schedule và node (Scheduler, Responder) lấy từ LDF **đầu tiên** trong danh sách. Hai LDF trên một network chỉ dùng để decode.
- Loại file phải khớp loại network: `.dbc` cho CAN, `.ldf` cho LIN. Sai loại thì báo lỗi.
- Decode khi hiển thị, không lưu vào Trace (giữ nguyên quyết định cũ). File database đọc một lần khi mở cấu hình hoặc khi thêm file. Có nút *Reload* trong Network setup.

### 5.5 Phần cứng và scan

**Scan.** Kết quả scan có thêm `ChannelInfo.bus_kinds: frozenset[BusKind]`, `fd_capable` và `device_key` (serial cộng loại thiết bị, dùng để nhóm).
- Phần Vector đọc driver config một lần. Channel nào có `XL_BUS_COMPATIBLE_LIN` thì thêm LIN, có `XL_BUS_COMPATIBLE_CAN` thì thêm CAN. Bit FD lấy từ `channelCapabilities`.
- `channel_id` giữ dạng `hw_type:hw_index:hw_channel` như hiện nay, để file cấu hình vẫn trỏ đúng channel khi cắm lại thiết bị.
- Backend ảo trả về 2 channel CAN ảo và 2 channel LIN ảo.

**CAN trên Vector** (`bm_hw/vector/vector_can.py`) bọc `can.interfaces.vector.VectorBus`:
- `app_name=None`, và `channel` là global channel index tra từ `channel_id` lúc mở. Như vậy không cần tạo app config trong Vector Hardware Config.
- `fd`, `bitrate`, `data_bitrate` và `sjw/tseg` (nếu có) lấy từ `CanParams`.
- **Init access.** Nếu driver không cấp init access, vì CANoe đang giữ channel, python-can vẫn mở được nhưng không đặt được bitrate, mà dùng bitrate app kia đã đặt. XL API vẫn cho nhận và gửi frame khi không có init access. Đề xuất: network vẫn chạy, Trace hiện cảnh báo *"Shared channel: bitrate is set by another application"*, việc gửi vẫn được phép. Đây là lợi thế so với LIN nên giữ lại (cần kiểm chứng trên phần cứng, HIL 3). Hành vi này chờ Chi xác nhận (mục 9, Q1).
- `listen_only=True` đặt chế độ silent của chip CAN: app không ACK và không gửi.
- Một thread đọc riêng gọi `recv(timeout)` và chuyển `can.Message` thành `CanEvent`. Error frame chuyển thành `ERROR_FRAME`, thay đổi trạng thái chip chuyển thành `BUS_OFF` và các kind tương ứng.
- `close()` gọi `shutdown()` của python-can, việc này deactivate channel, đóng port và đóng driver. Stop gọi deactivate nhưng giữ port, đúng quy tắc của Chi. Vì `VectorBus` không có hàm deactivate công khai, lớp bọc gọi `xldriver.xlDeactivateChannel` và `xlActivateChannel` qua handle của nó. Phần này nhỏ và cô lập, có test riêng trên phần cứng.

**LIN trên Vector**: giữ `VectorXlBus` (đổi tên thành `VectorLinBus`), với hai thay đổi:
- **Bỏ `reset_clock=True` khi activate.** Nếu cùng thiết bị có network CAN đang chạy, reset đồng hồ sẽ làm timestamp CAN nhảy. Thay vào đó, lấy offset bằng `xlGetSyncTime` lúc activate (5.6).
- `channel_infos` trả về cả channel CAN, bỏ bộ lọc chỉ lấy LIN.

`xlOpenDriver` và `xlCloseDriver` của Vector có đếm tham chiếu, nên nhiều port (python-can và wrapper LIN) trong cùng process dùng chung được. Cần kiểm chứng trên phần cứng (thêm vào kế hoạch HIL).

### 5.6 Đồng hồ chung

Mọi event trong Trace dùng `t_us` tính từ lúc Start, theo một đồng hồ duy nhất của Measurement:

- Lúc Start, Measurement ghi `t0 = time.perf_counter_ns()`.
- Mỗi bus báo timestamp phần cứng của nó. Lớp bọc giữ một offset giữa đồng hồ thiết bị và `perf_counter`, đo bằng `xlGetSyncTime` ngay sau activate; python-can đã làm sẵn việc này (`_time_offset`) và trả timestamp theo `time.time()`. Lớp bọc quy tất cả về `perf_counter_ns - t0`.
- Sai số giữa hai thiết bị cỡ vài chục µs đến 1 ms, đủ để đọc thứ tự trên Trace. Đồng bộ chính xác bằng cáp sync nằm ngoài phạm vi.
- Trace có thể nhận một lô event của network này với thời gian sớm hơn lô cuối của network khác. Measurement gom event của mọi network trong mỗi lần `drain` (50 ms) và sắp theo `t_us` trước khi đưa vào Trace. Event đến trễ hơn một chu kỳ drain vẫn được thêm, chỉ lệch thứ tự cục bộ. Trace chấp nhận điều này và không sắp lại phần đã hiển thị. *(Quyết định của Claude: không giữ lại event để chờ, vì giữ sẽ làm Trace chậm.)*

### 5.7 Measurement (thay Session)

```python
class Measurement:
    def __init__(self, config: MeasurementConfig, factory: BusFactory, clock=...)
    networks: dict[int, NetworkRuntime]
    trace: TraceStore                      # chung
    def connect(self) -> ConnectReport      # mở mọi network có enabled=True (claim channel)
    def start(self, clear=True) / stop() / disconnect()
    def drain(self) -> list[BusEvent]       # gom từ mọi dispatcher, sắp theo t_us, thêm vào trace

class NetworkRuntime:            # một network
    definition: NetworkDef
    bus: LinBus | CanBus
    database: MergedDatabase
    dispatcher: EventDispatcher
    stats: Stats                 # thống kê riêng của network
    state: NetworkState          # IDLE, CONNECTED, RUNNING, ERROR
    shared: bool                 # channel CAN không có init access (Q1)
    last_error: Exception | None
    # chỉ LIN: scheduler, responder (code hiện có)
    # chỉ CAN: cyclic: CyclicSender
```

Quy tắc:

- **Connect** mở từng network theo thứ tự. Network mở lỗi được đánh dấu ERROR và ghi lý do (ví dụ *"VN1611 LIN ch0 is in use by another application"*). Các network khác vẫn tiếp tục. `ConnectReport` liệt kê network nào được và network nào lỗi, để GUI hiện trong một hộp thoại.
- **Start, Stop, Disconnect** áp dụng cho mọi network. Mỗi bước chạy cho từng network trong `try/finally` riêng, lỗi một network không chặn network khác. Ngữ nghĩa giữ như PR #17: Stop chỉ deactivate, Disconnect mới nhả port và driver. `atexit` vẫn đóng mọi bus.
- Lỗi lúc đang chạy (rút thiết bị, bus-off) chỉ đưa network đó sang ERROR, kèm một event lỗi trong Trace. Measurement vẫn RUNNING.
- Sửa cấu hình network khi đang **Connected** thì phải Disconnect trước. Hộp thoại Network setup báo điều này. Thêm hoặc bỏ file database được phép bất kỳ lúc nào vì chỉ ảnh hưởng decode.
- `Session` hiện tại không giữ lại. Code của nó chuyển vào `NetworkRuntime` (LIN) và test được viết lại theo Measurement.

**Hiệu năng.** Mỗi network có một thread dispatcher, ngoài ra LIN Master có scheduler và CAN có cyclic sender. Việc decode chỉ chạy khi hiển thị. Tiêu chí:
- 2 CAN 500 kbit/s tải 70% (khoảng 7000 frame/s) cộng 1 LIN Master 19.2 kbit/s chạy 10 phút: không mất event;
- jitter header LIN p99 dưới 1 ms;
- GUI không đơ quá 100 ms.

Các tiêu chí này **không chặn** việc phát hành, nhưng phải đo sớm: ngay khi có `VectorCanBus` (giai đoạn 3) thì chạy một phép đo jitter trên phần cứng của Chi trước khi làm GUI. *(Quyết định của Claude.)* Nếu không đạt, bước tiếp theo là tách LIN scheduler sang process riêng (ngoài phạm vi đợt này, chỉ ghi lại hướng).

### 5.8 Trace chung

**Lưu trữ.** `TraceStore` thêm cột `network` (1 byte) và đổi hàng cố định thành 32 byte. Payload dài hơn 8 byte (CAN FD) nằm trong một **ring payload phụ**, hàng chính giữ offset tới đó.

```
t_us q | network B | kind B | flags H | id I | dlc B | len B | checksum B | data[8] 8s | fd_ofs I  ->  32 byte
```

- `flags` gom các cờ: extended, remote, fd, brs, esi, direction, checksum model.
- Ring payload phụ mặc định 16 MB. Khi ring này quay vòng, các hàng FD cũ hiện *"payload dropped"*.
- Một triệu event CAN/LIN cổ điển tốn khoảng 32 MB, chấp nhận được.

**Hiển thị.**
- Thêm cột **Network**, hiện tên network, mỗi network một màu nhạt cố định.
- Cột **ID** hiện `0x1A0` cho CAN chuẩn, `0x18DAF110x` cho CAN extended, và `0x21` cho LIN.
- Cột **DLC/Len**, **Data** (FD hiện 64 byte và wrap), **Name** (tên frame từ database), và **Decoded** như hiện nay.
- Hàng mở rộng ra để xem signal, như bản LIN hiện tại.

**Bộ lọc.** Thêm ô chọn nhiều network (mặc định All) cạnh bộ lọc text và Errors only. Bộ lọc text tìm theo tên frame và tên signal trong database của network tương ứng.

**Fixed mode.** Khóa là (network, id, extended). Mỗi network giữ bảng riêng, hiển thị gộp.

**Nhiều Trace.** Lệnh *View → New Trace window* mở thêm một `TraceDock` dùng chung `TraceStore` nhưng có bộ lọc network riêng, đặt sẵn theo network đang chọn. Trace thêm này được lưu vào file cấu hình (tên dock và bộ lọc). *Clear* xóa buffer chung, nên mọi Trace cùng trống. Nút này giữ đúng nghĩa *Clear* Chi đã duyệt.

Phác thảo:

```
┌ Trace ──────────────────────────────────────────────────────────────────────┐
│ [Scroll|Fixed]  Networks: [All ▾]  Filter: [________]  ☐ Errors only [Clear]│
│ Time(s)    Network   ID         Name          Dir Len Data             Decoded│
│ 12.004311  Body_CAN  0x1A0      BCM_Status    Rx  8   01 00 3C ...     Door…│
│ 12.004980  Seat_LIN  0x21       SeatPos       Rx  4   10 27 00 00      Pos=…│
│ 12.005102  Body_CAN  0x18DAF110x Diag_Req     Tx  8   02 10 03 ...          │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 5.9 Gửi frame CAN (dock *CAN Send*)

Dock có ô chọn network ở đầu (chỉ network CAN) và một bảng các dòng gửi:

| Cột | Ý nghĩa |
| --- | --- |
| ☐ | Bật hoặc tắt gửi theo chu kỳ cho dòng này |
| Name | Tên frame từ DBC, chọn từ danh sách. Hoặc để trống và nhập ID tay |
| ID / Ext | ID, và cờ extended |
| FD / BRS | Chỉ bật được khi network có FD |
| Len | Độ dài. Khi có DBC thì lấy theo DBC |
| Data | Sửa hex trực tiếp |
| Cycle (ms) | 0 nghĩa là chỉ gửi khi bấm *Send* |
| Send | Gửi một lần ngay |

- Chọn một dòng có DBC thì mở bảng signal bên dưới. Sửa giá trị vật lý hoặc giá trị logic của signal sẽ cập nhật Data (encode bằng cantools), sửa Data sẽ cập nhật lại signal. Cách này giống bảng signal trong Responder LIN.
- Các dòng gửi lưu vào file cấu hình theo từng network.
- Gửi theo chu kỳ chỉ chạy khi Measurement đang RUNNING. Stop dừng mọi chu kỳ.
- Network đang listen-only thì cả dock bị tắt và có dòng giải thích. Channel dùng chung với app khác thì theo Q1.
- Frame app gửi đi hiện trong Trace với Dir = Tx, lấy từ tx-confirmation mà driver trả về. python-can Vector có `receive_own_messages=True`.

Counter, CRC và E2E tự động không thuộc phạm vi đợt này.

### 5.10 Giao diện chung

**Thanh công cụ**: `Network setup…`, `Connect`, `Disconnect`, `Start`, `Stop`, cùng `Open…`/`Save`/`Save as…` cho file cấu hình.
- `Connect` mở mọi network theo cấu hình hiện có, không cần mở hộp thoại.
- Phím tắt F9 cho Start và Esc/F10 cho Stop, giống CANoe. *(Quyết định của Claude.)*

**Hộp thoại Network setup** (thay Connect dialog):

```
┌ Network setup ───────────────────────────────────────────────────────────┐
│ Networks                         │ Network: [Body_CAN        ]  Type: CAN │
│  ● Body_CAN   CAN  VN1610 ch1     │ Channel: [VN1610 (S/N 123) CAN 1  ▾]   │
│  ● Seat_LIN   LIN  VN1611 LIN 0   │          [Scan hardware]                │
│  ○ Spare_CAN  CAN  (no channel)   │ Bitrate: [500000▾]  ☐ CAN FD  Data: [—] │
│                                   │ ☐ Listen only                           │
│ [Add CAN] [Add LIN] [Remove]      │ Databases:                              │
│ [Duplicate]                       │   body.dbc         [Add…] [Remove]      │
│                                   │   body_ext.dbc     [Up] [Down] [Reload] │
│                                   │   ⚠ 0x1A0 defined in both files        │
│                                   │ ☑ Enabled                     [OK][Cancel]│
└───────────────────────────────────────────────────────────────────────────┘
```

- Network LIN hiện các trường Role, Baudrate và Version, như Connect dialog hiện nay.
- Ô Channel chỉ liệt kê channel đúng loại. Channel đã gắn vào network khác thì mờ đi, ghi *"used by Seat_LIN"*. Channel đang bị app khác dùng thì ghi *"In use"*. Channel không còn được tìm thấy thì giữ trong ô, ghi *"(not found)"*.
- Dấu ● hoặc ○ cho biết network đang bật hay tắt.

**Thanh trạng thái**: mỗi network một nhãn nhỏ kèm màu trạng thái, ví dụ `Body_CAN ● 2140 fr/s 38%` hoặc `Seat_LIN ● Master`. Network lỗi có màu đỏ, di chuột vào thì hiện lý do.

**Dock hiện có**: Scheduler, Responder và Signals & statistics thêm ô chọn network ở đầu. Scheduler và Responder chỉ liệt kê network LIN. Signals & statistics dùng cho cả hai loại: bảng signal lấy từ database của network, thống kê bus load tính theo bitrate của network (CAN tính cả stuff bit ước lượng).

**Trường hợp chỉ có một network LIN** vẫn giữ thao tác ngắn như hiện nay. Lần đầu mở app mà chưa có cấu hình, app tạo sẵn một network LIN tên `LIN1` từ `settings.json` cũ (channel, role, baudrate, LDF). Người dùng chỉ việc bấm Connect.

### 5.11 File cấu hình và settings

- `.bmcfg` là JSON có `schema_version: 2`. Đọc dễ dãi như `project.py` hiện nay: thiếu trường thì lấy mặc định, trường lạ bỏ qua, file từ phiên bản mới hơn thì báo lỗi nêu tên trường.
- Nội dung gồm: `networks[]` (theo `NetworkDef`), các dòng Responder và Scheduler cho mỗi network LIN, các dòng CAN Send cho mỗi network CAN, danh sách Trace và bộ lọc của chúng, và `window_state`.
- File `project.py` v1 (một LIN) đọc được và chuyển thành cấu hình có một network LIN.
- `settings.json` giữ thêm `last_config` (đường dẫn file cấu hình mở gần nhất) và danh sách *Recent*. Khi mở app, cấu hình cuối được nạp lại nhưng **không** tự Connect.
- Ghi file theo kiểu atomic (ghi tạm rồi rename), như `project.py`.
- Đường dẫn database lưu tương đối so với file cấu hình nếu nằm cùng cây thư mục.

**Log** (ngoài phạm vi, chừa chỗ): `LogSink` nhận `BusEvent` có `network`. Writer ASC sau này ánh xạ mỗi network sang một số channel ASC, CAN và LIN đánh số riêng như CANoe.

### 5.12 Phụ thuộc mới

| Gói | Dùng để | Ghi chú |
| --- | --- | --- |
| `python-can` 4.6.x | CAN trên Vector, CAN ảo | Kéo theo `wrapt`, `packaging`, `typing_extensions`. Thêm extra `pywin32` trên Windows để nhận event không phải polling. |
| `cantools` 46.x | Đọc DBC, encode/decode | Kéo theo `bitstruct` (đã có), `textparser`, `diskcache`, `argparse_addfile`, `crccheck`. |

Cần chạy lại `uv pip compile`, cập nhật `download_packages.bat` và kiểm tra `setup.bat` cài offline được.

## 6. Test

- **Core**: `MeasurementConfig` đọc/ghi và chuyển v1; các ràng buộc ở 5.1; `MergedDatabase` (gộp, cảnh báo trùng, decode DBC có multiplex và FD); `TraceStore` mới (hàng 32 byte, ring FD, bộ lọc network); `CyclicSender` với clock giả.
- **App**: Measurement với một bus LIN ảo và hai bus CAN ảo (python-can `virtual`). Kiểm tra connect khi một network lỗi, start/stop/disconnect, lỗi giữa chừng chỉ ảnh hưởng một network, và `drain` sắp theo thời gian.
- **HW contract**: bộ test hợp đồng `Bus` hiện có (`test_bus_contract.py`) chạy cho cả `VirtualCanBus` và `VectorCanBus` với python-can giả.
- **GUI**: Network setup (thêm, xóa, kiểm tra trùng, channel mờ), Trace có cột Network và Trace thêm, dock CAN Send (encode/decode hai chiều).
- **HIL** (Chi chạy trên Windows):
  1. VN1610 CAN ch1 nối VN1611 CAN, gửi và nhận chéo;
  2. CAN và LIN trên cùng VN1611;
  3. CANoe giữ channel CAN, app vẫn nghe được;
  4. rút một thiết bị khi đang chạy;
  5. đo tải theo 5.7;
  6. kiểm chứng đếm tham chiếu của `xlOpenDriver` khi python-can và wrapper LIN cùng chạy.

## 7. Chia giai đoạn (gợi ý cho kế hoạch)

Mỗi giai đoạn là một PR tách từ `main`, không stack.

0. Đổi tên package (nếu Chi đồng ý), chỉ cơ học.
1. Lõi trung lập: `Bus`, `BusEvent`, `NetworkDef`, config `.bmcfg`, `TraceStore` mới. LIN chạy như cũ qua Measurement với một network.
2. Database: `SignalDatabase`, DBC qua cantools, gộp nhiều file.
3. CAN: `CanBus`, `VirtualCanBus`, `VectorCanBus` (python-can), `CyclicSender`, scan CAN, cập nhật wheel offline.
4. GUI: Network setup, Trace chung và Trace thêm, thanh trạng thái, ô chọn network trong các dock.
5. Dock CAN Send.
6. HIL trên phần cứng của Chi và chỉnh sửa theo kết quả.

Ghi chú: monitor LIN qua VN1611 đã chạy được trên phần cứng của Chi (2026-12-15, sau PR #17). Phần Master/Responder trên phần cứng thật vẫn nên được thử lại ở giai đoạn 1.

## 8. Để lại cho người thực hiện

- Màu riêng của từng network, cách bố trí chi tiết các dock.
- Cách tính bus load CAN: ước lượng stuff bit theo công thức trung bình hay theo dữ liệu thực.
- Kích thước mặc định của ring payload FD.
- Tên hiển thị channel, ví dụ `VN1610 (S/N 12345) CAN 1`.

## 9. Câu hỏi mở

- **Q1.** Khi CANoe (hoặc app khác) đang giữ một channel CAN, app nên: (a) dùng chung channel, nhận và gửi được, có cảnh báo (đề xuất); (b) dùng chung nhưng chỉ nghe, tắt gửi; hay (c) báo lỗi và không mở network đó, giống LIN?
