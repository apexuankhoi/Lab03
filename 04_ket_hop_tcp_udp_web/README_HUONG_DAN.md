# Bộ Lab Kết Hợp Buổi 2 & Buổi 3 — Tầng Giao Vận (TCP/UDP) & Ứng Dụng Socket

Bộ ứng dụng thống nhất toàn bộ yêu cầu thực hành của **Lab Buổi 2 (`Socket_Lab`)** và **Lab Buổi 3 (`lab_transport_web`)**, đồng thời khắc phục triệt để độ trễ Voice/Video/Livestream trong phòng Group Chat bằng kiến trúc **Hybrid TCP + UDP Real-time**.

---

## 1. Cách khởi động nhanh
1. Double-click **`START_LAB.bat`** (tự động kiểm tra Python 3, `pip`, cài đặt và xác minh `sounddevice`, sau đó mở trình duyệt tại `http://127.0.0.1:8765`).
2. Nếu muốn thực hành nhiều Client trên **cùng 1 laptop** (ví dụ 1 Server + 2 Client trong phòng Group Chat): bấm nút **`➕ Mở cửa sổ Client mới`** ngay góc phải trên giao diện Web, hoặc chạy **`START_NEW_CLIENT.bat`**.

---

## 2. Đối chiếu đầy đủ yêu cầu bài học trong 2 file `.docx`

### A. Yêu cầu từ `Lab_Buoi3_TCP_UDP_Web.docx` (Tầng Giao Vận)
- **Kiểm tra IP LAN & Thiết bị âm thanh:** Hiển thị danh sách IPv4 LAN/Wi-Fi (bấm để copy), nút *Làm mới IP*, danh sách chọn Microphone & Loa/Tai nghe và nút *Kiểm tra Microphone / Loa* mở thử trực tiếp cấu hình `16 kHz, mono, int16`.
- **Tab `B3 · Bài 1` — Text TCP vs UDP & Thí nghiệm Port:**
  - So sánh trực tiếp **TCP** (`LISTEN → CONNECT → ACCEPT`, gửi nhiều tin nhắn trên cùng 1 connection, nhận `ACK_APP`) và **UDP** (gửi từng `datagram`, log ghi rõ không có `accept()`).
  - Thí nghiệm đổi Port `5001 → 5002` để chứng minh IP định danh máy đích còn Port phân kênh tới đúng socket/tiến trình.
- **Tab `B3 · Bài 2` — Gọi thoại 2 máy (UDP Loss/Jitter vs TCP):**
  - Tương thích 100% giao thức dây (`VOICE_LAB_HELLO` / `VOICE_LAB_OK` / `AUD0 + uint32 seq + 640B PCM 20ms`) với bản `lab_transport_web` gốc.
  - Kéo thanh trượt **Mô phỏng mất gói UDP `0% → 10% → 20% → 30%`** ngay trong cuộc gọi.
  - Giải quyết sẵn **Thử thách 1 & 2** trong tài liệu: hiển thị trực tiếp **UDP Sequence Number** và thanh trượt **Mô phỏng Jitter `0–180 ms`**.

### B. Yêu cầu từ `Lab_Buoi2_Base_Nang_cao.docx` (Ứng Dụng Socket)
- **Tab `B2 · Bài 1` — Chat 1:1 TCP (Base + Nâng cao A):**
  - Chạy được cả Server và Client (trên 1 máy hoặc 2 máy), hiển thị rõ **Local Endpoint** và **Remote Endpoint** (Checkpoint Base 3), nút thử sai Port `5009` (Checkpoint Base 4).
  - Tích hợp sẵn **Nâng cao A**: lệnh `/count` (đếm đúng số tin dữ liệu, bỏ qua lệnh điều khiển), `/help`, `/quit`.
- **Tab `B2 · Bài 2` — Truyền File TCP (Nâng cao B):**
  - Giao thức `<tên_tệp>|<số_byte>\n` → dữ liệu nhị phân → `OK|<tên_tệp>|<số_byte>\n`.
  - Hỗ trợ kéo-thả tệp và có sẵn `sample.txt` (ASCII) + `sample_tieng_viet.txt` (UTF-8 có dấu).
  - Tự động phân tích xác nhận và kết luận **`KHỚP`** hoặc **`KHÔNG KHỚP`**, kèm công tắc **Giả lập Server báo sai số byte 1 lần** (vẫn lưu nguyên vẹn tệp thật trên ổ đĩa).
- **Tab `B2+B3 · Bài 3` — Phòng Group Chat Discord + UDP Voice/Video/Livestream (Nâng cao C):**
  - Tích hợp sẵn **Nâng cao C**: gõ `/who` (hoặc bấm nút `👥 /who`) để Server trả **riêng** danh sách người đang online cho người hỏi (không phát thành tin chung).
  - Hỗ trợ đầy đủ `#phòng-chung`, nhắn riêng `@DM`, 4 Minigames (`Caro 8×8`, `Oẳn Tù Tì`, `Đoán Số`, `Tính Nhanh`), Voice/Webcam/Livestream màn hình.

---

## 3. Cải tiến triệt tiêu độ trễ Voice & Video ở Group Chat
1. **Tách kênh Media sang UDP nhị phân (`GAV1`, Port UDP 5002):** Tách hoàn toàn âm thanh (`32 ms` raw PCM chunks dưới ngưỡng MTU) và hình ảnh JPEG khỏi kết nối TCP Chat, xóa bỏ hiện tượng *Head-of-Line Blocking* trên TCP và loại bỏ 33% phình dung lượng Base64 qua mạng.
2. **Server UDP Fan-out O(1) không khóa nghẽn chéo:** Server chuyển tiếp trực tiếp gói UDP nhị phân bằng `sendto()`, một người nhận mạng yếu không còn làm trễ người gửi hay các thành viên khác.
3. **Ghép mảnh & Hủy ngay khung hình cũ (Stale-Frame Drop):** Bên nhận tự động hủy các khung hình cũ bị rớt mảnh ngay khi khung hình mới hơn đến đủ; `UnifiedHub` chỉ giữ duy nhất 1 khung hình mới nhất mỗi người gửi và tách riêng hàng đợi Audio.
4. **Cầu nối Browser ↔ Python bằng HTTP/1.1 Keep-Alive + `TCP_NODELAY` + Binary `toBlob`:** Không mở kết nối HTTP/1.0 mới mỗi gói, chống xếp hàng `inFlight` trên trình duyệt, và không vẽ lại DOM (`applyState`) khi nhận luồng media.
