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
.venv\Scripts\lin-monitor
```

Bấm **Connect…**, **Scan hardware**, chọn kênh VN1611, vai trò, baud, chọn file LDF, bấm Connect rồi Start.

## Những điều chưa kiểm chứng được (cần xem kết quả thật)

Prototype các hàm `xlLin*` (SetChannelParams, SetDLC, SetChecksum, SetSlave, SwitchSlave, SendRequest, WakeUp) được viết theo tài liệu Vector nhưng chưa đối chiếu được với `vxlapi.h`. Nếu một hàm báo lỗi hoặc treo, đó là nơi cần sửa trước tiên (file `src/lin_hw/vector/xlapi.py`).

| Điều cần kiểm chứng | Giả định hiện tại |
| --- | --- |
| Kích thước bảng `xlLinSetDLC` / `xlLinSetChecksum` | 60 phần tử (ID 0x00 đến 0x3B), mình truyền buffer 64 byte cho an toàn |
| LIN 2.2 | Cấu hình như LIN 2.1 vì XL API không có hằng 2.2 |
| Phản hồi của chính ứng dụng | `xlLinSetSlave` rồi `xlLinSwitchSlave(ON)`; tắt/bật bằng `xlLinSwitchSlave` khi đang chạy |
| Sửa data phản hồi khi bus đang chạy | Gọi lại `xlLinSetSlave` với ID đã đăng ký |
| Cờ lỗi checksum của sự kiện LIN_MSG | `(flags & 0x81) == 0x81` là checksum error; cờ `0x40` là frame do chính kênh gửi (Tx) |
| Kênh đang bị ứng dụng khác dùng | Dựa vào cờ `isOnBus` của cấu hình kênh và quyền init khi mở cổng |
| Timestamp | Nano giây, bắt đầu từ 0 khi kích hoạt kênh (`XL_ACTIVATE_RESET_CLOCK`) |
| Go-to-sleep của Master | Chưa cài (báo lỗi rõ ràng), cần thử trên thiết bị |
