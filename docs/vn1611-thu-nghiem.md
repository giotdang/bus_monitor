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

Bấm **Connect…**, **Scan hardware**, chọn kênh VN1611, vai trò, baud, chọn file LDF, bấm Connect rồi Start.

## Giai đoạn 1 (lõi nhiều network): thử lại để chắc không có gì hỏng

Giai đoạn 1 thay phần lõi bên dưới (Session thành Measurement với một network LIN), giao diện vẫn như cũ. Cần chạy lại trên VN1611 để xác nhận hành vi không đổi:

1. Mở app, **Connect…** → **Scan hardware**, chọn kênh LIN của VN1611, Role = Master, chọn file LDF, bấm Connect.
2. **Start**. Schedule từ LDF chạy, Trace hiện frame, thanh trạng thái ghi `Running · Master · 19200 bit/s · <tên kênh>`.
3. Trong **Responder**, bật trả lời cho một frame của slave. Frame đó xuất hiện trong Trace với data đã đặt.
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
