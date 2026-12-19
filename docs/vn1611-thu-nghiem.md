# Chạy thử trên VN1611 (Windows)

Backend Vector đã được viết và kiểm thử bằng DLL giả (`FakeXlApi`), chưa chạy trên thiết bị thật.
Tài liệu này là các bước chạy thử đầu tiên và danh sách những điều cần kiểm chứng.

## Chuẩn bị

1. Máy Windows 64-bit, đã cài **Vector Driver Setup** (có `vxlapi64.dll`) và VN1611 cắm USB.
2. **Đóng CANoe** và mọi chương trình Vector khác: mỗi kênh LIN chỉ một ứng dụng dùng.
3. LIN cần nguồn: cấp 12 V vào chân VBAT của đầu nối LIN (nếu không có nguồn, bus không hoạt động và sẽ không có sự kiện nào).
4. Cài Python 3.12 trở lên, rồi trong thư mục repo:
   ```
   pip install uv
   uv venv
   uv pip install -e ".[dev,gui]"
   ```

## Bước 1: thử nhanh bằng script (không cần giao diện)

```
.venv\Scripts\python tools\vn1611_probe.py
```

Script liệt kê kênh, mở kênh LIN đầu tiên làm Master 19200 bit/s, gửi header ID 0x10 mỗi 10 ms trong 3 giây rồi in các sự kiện và jitter. Nếu chưa nối ECU nào, các sự kiện phải là `NO_RESPONSE`. Chép toàn bộ output gửi lại cho mình.

## Bước 2: chạy các test phần cứng

```
set LIN_HIL=1
.venv\Scripts\pytest -m hil tests\hil -v
```

Gồm: mở/đóng kênh, header trên bus trống cho `NO_RESPONSE`, và đo jitter scheduler trong 5 giây (mục tiêu dưới ±1 ms).

## Bước 3: dùng giao diện

```
.venv\Scripts\bus-monitor
```

Từ giai đoạn 4, app không còn nút Connect/Disconnect. Bấm **Network setup…**, chọn network (lần đầu app tự tạo `LIN1` từ lựa chọn Connect cũ), ở nút **Channel** bấm **Scan hardware** rồi chọn kênh VN1611, ở nút **Databases** thêm file LDF, bấm OK rồi **Start** (F9). **Stop** (F10 hoặc Esc) nhả mọi channel.

Các mục giai đoạn 1 đến 3 bên dưới viết cho giao diện cũ; với bản mới, thay "Connect" bằng các bước ở trên.

## Giai đoạn 1 (lõi nhiều network): thử lại để chắc không có gì hỏng

Giai đoạn 1 thay phần lõi bên dưới (Session thành Measurement với một network LIN), giao diện vẫn như cũ. Cần chạy lại trên VN1611 để xác nhận hành vi không đổi:

1. Mở app, **Connect…** → **Scan hardware**, chọn kênh LIN của VN1611, Role = Master, chọn file LDF, bấm Connect.
2. **Start**. Schedule từ LDF chạy, Trace hiện frame, thanh trạng thái ghi `Running · Master · 19200 bit/s · <tên kênh>`.
3. Trong **LIN Send** (trước đây tên là Responder), bật trả lời cho một frame của slave. Frame đó xuất hiện trong Trace với data đã đặt.
4. **Stop**, rồi **Start** lại ngay. Chạy tiếp bình thường, không báo "In use".
5. **Stop**, rồi **Disconnect**. Mở CANoe (hoặc Vector Hardware Config): CANoe phải dùng được channel LIN đó.
6. Đóng CANoe, Connect lại trong app: phải được.

Nếu bước nào khác bản trước (PR #17), chụp màn hình thanh trạng thái và thông báo lỗi rồi gửi lại.

## Giai đoạn 2 (database DBC): cài lại thư viện

Giai đoạn 2 thêm thư viện `cantools` và `python-can`. Trước khi chạy bản mới:

1. Trên máy có internet, chạy `download_packages.bat`. Thư mục `packages\` phải có thêm `cantools-46.0.0`, `python_can-4.6.1` và `wrapt-1.17.3-cp312-cp312-win_amd64`.
2. Trên máy đích, chạy `setup.bat`.
3. Mở app và Connect như ở giai đoạn 1. Trace và Signals vẫn decode LIN như trước.

File `samples/demo_body.dbc` dùng để thử decode CAN (giai đoạn 3, xem mục bên dưới).

## Giai đoạn 3 (CAN): chạy bằng script `tools/run_config.py`

Giao diện chưa có hộp thoại Network setup (giai đoạn 4), nên CAN được thử bằng script chạy không giao diện. Script đọc một file `.bmcfg`, Connect, Start, in số frame mỗi giây, rồi Stop và Disconnect (kể cả khi bấm Ctrl+C). Khi báo kết quả, hãy dán lại **toàn bộ** output.

### Lấy channel id

```
python tools/run_config.py --list
```

Mỗi dòng có dạng `vector <hw_type:hw_index:hw_channel>: <tên channel> [CAN FD]`. Ví dụ `vector 73:0:0: VN1610 Channel 1 (S/N 12345) [CAN FD]`. Mở `samples\bench_vn1610_vn1611.bmcfg` bằng Notepad và sửa ba giá trị `channel_id` cho đúng máy:

- `Body_CAN`: VN1610 CAN1 (500 kbit/s, gửi `0x1A0` mỗi 10 ms);
- `Echo_CAN`: CAN của VN1611;
- `Seat_LIN`: LIN của VN1611 (Master, 19200, schedule `NormalTable`).

`tools\vn1611_probe.py` cũng in channel id, nhưng chỉ liệt kê LIN.

### AT-02 bản script: hai CAN nối nhau

1. Nối VN1610 CAN1 với CAN của VN1611 (CAN_H với CAN_H, CAN_L với CAN_L), có điện trở 120 Ω ở cả hai đầu. Cấp 12 V cho chân LIN của VN1611 nếu muốn thử LIN cùng lúc.
2. Đóng CANoe.
3. Chạy `python tools/run_config.py samples\bench_vn1610_vn1611.bmcfg --seconds 30`.
4. Kỳ vọng:
   - `Body_CAN` có `tx` tăng khoảng 100 mỗi giây, `Echo_CAN` có `rx` tăng tương ứng, `errors 0`;
   - dòng Summary `Body_CAN: cyclic 0x1A0 lateness ...` cho biết độ trễ chu kỳ (mean/p99/max).

Nếu `Body_CAN` báo `transmit queue is full`, nghĩa là không có node nào ACK frame (kiểm tra dây và điện trở). Dòng đó tự tắt, các network khác vẫn chạy.

### AT-05: một channel bị CANoe giữ

1. Mở CANoe, cấu hình dùng VN1610 CAN1 và bắt đầu measurement.
2. Chạy lại lệnh ở AT-02.
3. Kỳ vọng: dòng `Connect: Body_CAN FAILED: Vector: VN1610 ... is in use by another application ...`, còn `Echo_CAN` và `Seat_LIN` vẫn connect và chạy.

### Đo sớm AT-10 (10 phút)

```
python tools/run_config.py samples\bench_vn1610_vn1611.bmcfg --seconds 600
```

Gửi lại các dòng Summary: jitter schedule LIN (p50/p99/max) và độ trễ chu kỳ CAN (mean/p99/max). Số đo này dùng để quyết định ở giai đoạn 4 có cần giữ lại event để sắp đúng thứ tự giữa các network hay không.

### Test phần cứng tự động

```
set LIN_HIL=1
set BM_CAN_A=<channel id của VN1610 CAN1>
set BM_CAN_B=<channel id của CAN trên VN1611>
pytest -m hil tests\hil
```

`test_hundred_frames_arrive` cần hai CAN nối nhau như ở AT-02. `test_channel_held_by_canoe_is_in_use` chỉ chạy khi CANoe đang giữ `BM_CAN_A`, nếu không thì được bỏ qua.

### Thay đổi về thời gian LIN

Từ giai đoạn 3, LIN không còn reset đồng hồ thiết bị khi Start (`XL_ACTIVATE_RESET_CLOCK`), vì việc đó làm lệch đồng hồ của CAN trên cùng VN1611. Thời gian event LIN được tính từ `xlGetSyncTime` đọc ngay trước khi kích hoạt channel. Nếu thời gian trong Trace LIN trông sai (âm, nhảy lớn), hãy báo lại.

## Giai đoạn 4 (Network setup, Start/Stop kiểu CANoe)

Giao diện mới chạy giống measurement của CANoe:

- **Network setup…** mở cây `Networks > CAN Networks / LIN Networks > network > Channel, Databases`. Mỗi network có ô **Active**. Network Inactive không chạy.
- **Start** (F9) chiếm và kích hoạt channel của mọi network Active. Network nào không mở được thì hiện trong một hộp thoại tổng hợp, các network khác vẫn chạy.
- **Stop** (F10 hoặc Esc) dừng và **nhả mọi channel**. Trace giữ nguyên đến lần Start sau. LIN Send, Scheduler vẫn sửa được khi đã Stop, thay đổi áp dụng ở lần Start sau.
- Thanh trạng thái có một nhãn cho mỗi network Active: chấm xám là đã dừng, xanh là đang chạy, đỏ là lỗi (di chuột vào để xem lý do).
- **Open…**, **Save**, **Save as…** và **File → Recent** làm việc với file `.bmcfg`. Mở app thì nạp lại file gần nhất nhưng không tự Start.

`tools/run_config.py` vẫn giữ để đo không cần giao diện (xem mục giai đoạn 3).

### AT-01: tạo cấu hình, lưu, mở lại

Chạy được với backend ảo (`simulated`), không cần phần cứng.

1. **Network setup…**. Bấm **Add CAN** hai lần và **Add LIN** một lần. Đổi tên thành `Body_CAN`, `Chassis_CAN`, `Seat_LIN`.
2. Ở từng network, chọn nút **Channel** rồi chọn kênh (với backend ảo: `Virtual CAN 1`, `Virtual CAN 2`, `Virtual bus 1`). Kênh đã gắn cho network khác hiện mờ, có chữ `used by …`.
3. `Body_CAN`: bitrate 500000, bật **CAN FD**, data bitrate 2000000. Ở **Databases** thêm `samples/demo_body.dbc`. `Seat_LIN`: thêm `samples/demo_lin22.ldf`.
4. OK, **Save as…** đặt tên `at01.bmcfg`. Đóng app.
5. Mở app: cấu hình `at01.bmcfg` được nạp lại (tiêu đề cửa sổ có tên file), chưa Start. Mở **Network setup…** kiểm tra mọi thông số còn đúng.
6. Sửa một thông số, đóng app: app hỏi Save / Discard / Cancel. Chọn Cancel thì app không đóng.

### AT-04: CAN và LIN cùng chạy trên VN1611

Cần VN1611 (một CAN FD và một LIN) nối với bus thật hoặc ECU.

1. Network setup: một CAN network trên kênh CAN của VN1611 và một LIN network trên kênh LIN của VN1611, mỗi network có database tương ứng.
2. **Start**. Trace chung hiện frame của cả hai network, cột **Network** có màu riêng cho từng network. Cột ID: CAN `0x1A0`, CAN 29-bit `0x18DAF110x`, LIN `0x21`.
3. Xem thời gian trong Trace: các event của hai network xen kẽ nhau theo thời gian, không có đoạn nhảy lùi lớn. Nếu thấy event của một network luôn đến trễ một khoảng cố định, chụp màn hình gửi lại.
4. **Stop**. Mở CANoe: CANoe dùng được cả hai kênh. Đóng CANoe, **Start** lại trong app: phải được.
5. Bỏ chọn **Active** của network CAN (Network setup), **Start**: chỉ LIN chạy, nhãn CAN không còn trên thanh trạng thái.

### AT-08: hai DBC trùng ID

Chạy được với backend ảo.

1. Tạo hai file DBC cùng định nghĩa ID `0x1A0` (ví dụ chép `samples/demo_body.dbc` thành `body_ext.dbc` rồi đổi tên message).
2. Network setup, network CAN, nút **Databases**: thêm cả hai file. File thứ hai có dấu ⚠ trong cây, khung bên dưới có cảnh báo nêu `0x1A0` và tên hai file. File đứng trước thắng.
3. Dùng **Up**/**Down** đổi thứ tự, OK, Start: Trace decode theo file đứng đầu.

### AT-12: Trace thêm và Clear

Chạy được với backend ảo.

1. Cấu hình có ít nhất một CAN và một LIN. **View → New Trace window…**, đặt tên `LIN only`, chỉ chọn network LIN.
2. **Start**. Trace chính hiện mọi network, `LIN only` chỉ hiện LIN. Nút **Networks** trong mỗi Trace cũng lọc được.
3. Bấm **Clear** ở `LIN only`: mọi Trace cùng trống, bộ đếm ở Signals & statistics về 0.
4. **Save**, đóng app, mở lại: cửa sổ `LIN only` và bộ lọc của nó được mở lại.

## Giai đoạn 5 (dock CAN Send)

Bàn thử: VN1610 CAN 1 nối VN1611 CAN (hai network CAN trong cùng một cấu hình). Gắn
`samples/demo_body.dbc` cho cả hai network để cả hai cùng decode được.

### AT-02: gửi theo chu kỳ 10 ms giữa hai network

1. Network setup: hai network CAN 500 000 bit/s, mỗi cái một channel, cả hai Active, cùng
   gắn `demo_body.dbc`. Trên network A bấm **Send frames…** để mở dock *CAN Send*.
2. Trong dock, **Add row**, gõ `BodyStatus` vào cột *Name*: ID tự điền `0x1A0`, *Len* thành 8.
   Chọn dòng đó, bảng signal bên dưới hiện `Speed`, `Temp`, `DoorState`; đặt `Speed` = 100.
3. Đặt *Cycle (ms)* = 10 rồi **Start** (F9). Tích ô *On* của dòng.
4. Kỳ vọng: Trace của network A hiện `Tx`, network B hiện `Rx`, cùng tên `BodyStatus` và
   `Speed = 100 km/h`. *Signals & statistics* của B đếm khoảng 100 frame/giây.
5. Bấm nút **Send** của dòng khi *Cycle* = 0: đúng một frame đi ra, hiện ở cả hai Trace.

### AT-03: CAN FD 500k/2M, frame 64 byte có BRS

1. Cùng bàn thử, đổi cả hai network sang **CAN FD**, data bitrate 2 000 000.
2. Dòng gửi theo `FdFrame` (`0x300`): cột *FD* bật được, *Len* = 64, bật thêm *BRS*.
3. **Start**, tích *On* với chu kỳ 10 ms.
4. Kỳ vọng: bên nhận thấy đủ 64 byte, cột FD và BRS trong Trace đều bật, signal `Big` decode đúng.

### Sửa data khi đang gửi theo chu kỳ (CTX-06)

1. Khi dòng 10 ms đang chạy, sửa một byte trong cột *Data* (hoặc một giá trị trong bảng signal).
2. Kỳ vọng: bên nhận thấy giá trị mới ngay ở lần gửi kế tiếp, không có khoảng dừng và chu kỳ
   không bị dời (khoảng cách giữa các frame vẫn 10 ms).

### Listen only và Stop

1. Đặt network A thành **Listen only** trong Network setup: dock *CAN Send* xám hết và có dòng
   giải thích.
2. Bỏ Listen only, Start lại, bật một dòng chu kỳ rồi **Stop** (F10): frame ngừng ngay, ô tích
   *On* vẫn còn để lưu vào file; Start lại thì dòng gửi tiếp.

### Chạy không cần giao diện

`uv run python tools/run_config.py <file.bmcfg>` gửi các dòng `can_send` đã lưu trong file
(`--list` in ra channel id). Dùng khi muốn kiểm tra nhanh phần gửi mà không mở app.

## Những điều chưa kiểm chứng được (cần xem kết quả thật)

Prototype các hàm `xlLin*` (SetChannelParams, SetDLC, SetChecksum, SetSlave, SwitchSlave, SendRequest, WakeUp) được viết theo tài liệu Vector nhưng chưa đối chiếu được với `vxlapi.h`. Nếu một hàm báo lỗi hoặc treo, đó là nơi cần sửa trước tiên (file `src/bm_hw/vector/xlapi.py`).

| Điều cần kiểm chứng | Giả định hiện tại |
| --- | --- |
| Kích thước bảng `xlLinSetDLC` / `xlLinSetChecksum` | 60 phần tử (ID 0x00 đến 0x3B), mình truyền buffer 64 byte cho an toàn |
| LIN 2.2 | Cấu hình như LIN 2.1 vì XL API không có hằng 2.2 |
| Phản hồi của chính ứng dụng | `xlLinSetSlave` rồi `xlLinSwitchSlave(ON)`; tắt/bật bằng `xlLinSwitchSlave` khi đang chạy |
| Sửa data phản hồi khi bus đang chạy | Gọi lại `xlLinSetSlave` với ID đã đăng ký |
| Cờ lỗi checksum của sự kiện LIN_MSG | `(flags & 0x81) == 0x81` là checksum error; cờ `0x40` là frame do chính kênh gửi (Tx) |
| Kênh đang bị ứng dụng khác dùng | Dựa vào cờ `isOnBus` của cấu hình kênh và quyền init khi mở cổng |
| Timestamp LIN | Nano giây theo đồng hồ thiết bị; app trừ đi `xlGetSyncTime` đọc ngay trước khi kích hoạt (không reset đồng hồ) |
| CAN: chip state | Hỏi `xlCanRequestChipState` mỗi 500 ms; chỉ ghi vào Trace khi trạng thái đổi |
| CAN: kênh bị app khác giữ | python-can không báo lỗi; app tự kiểm tra quyền init (`permission_mask`) |
| CAN: CANoe giữ kênh với bitrate khác | python-can báo lỗi cấu hình khi mở; app đóng cổng và vẫn báo "in use" |
| CAN: đồng hồ | Mỗi lần Start đồng bộ lại `xlGetSyncTime` với giờ PC (dự phòng `xlGetChannelTime`) |
| Go-to-sleep của Master | Chưa cài (báo lỗi rõ ràng), cần thử trên thiết bị |
| CAN: xác nhận frame app gửi (Tx) | `receive_own_messages=True` của python-can; chưa đối chiếu trên VN1610 |
