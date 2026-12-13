# Báo cáo kiểm định TFT VN Coach v1.6.5 và định hướng phát triển

Ngày 13/12/2026. File `tft-vn-coach-v1.6.5.zip` trên Drive:
392.245 byte, MD5 `bede47ecf56305d38d4f4f2b9e297059`, 26 file,
16.380 dòng Python chạy thật + 6.457 dòng test.

## Kết luận ngắn

v1.6.5 là bản tốt nhất từ trước tới nay: đóng gói đạt, test 206/206 PASS
(sau sync cache một lần), demo exit 0, gần như toàn bộ đề bài đợt 1/2,
giao diện 3 lớp, vẽ đè sàn, túi trang bị đều đạt. Một sai lệch lớn:
**AUTO bị gỡ toàn bộ và khóa read-only bằng test 199**, trái yêu cầu
auto Nguyễn chốt 13/12; AGENT.md tuyên bố gỡ theo chốt của Nguyễn sau
khi Vanguard chặn SendInput lỗi 87 — cần Nguyễn xác nhận đúng/sai.
Khoảng cách tới chuẩn tự động nhà máy nằm ở vận hành, không ở tính năng.

## Cửa 1 — Đóng gói: đạt
Không lọt runtime/model/cache/log; .bat ASCII+CRLF; version nhất quán;
requirements ghim rapidocr 1.4.4 + Python 3.12 đúng bài học máy thật.
P1: README ghi checksum/dung lượng zip không khớp file thật.
P2: README "giải nén sạch 206/206" thiếu điều kiện sync trước;
2 file nghiên cứu q11/q12 thừa; số đo máy thật trong AGENT.md
(60/60 ô túi đồ, ±0,5px hex) không có SESSION_REPORT kèm đối chiếu.

## Cửa 2 — Test/demo: đạt
Chưa sync: báo rõ chạy --sync, không traceback. Có cache:
206/206 PASS ~21 giây, demo exit 0 patch 19.1c 63 comps.
Tăng 26 test so v1.5.0, module mới item_bench/overlay_v16/
overlay_state/templates đều có test thật.

## Cửa 3 — Đối chiếu đề bài: đạt gần hết
Đợt 1: khóa OCR chung, OpenProcess=0 (GetWindowTextW/ClassName),
dHash bỏ dải lõi, poll 200ms ROI nhỏ, HP 1–100, gold-unknown trung thực.
Đợt 2: tier lõi MetaTFT thật 2 tầng, README độ trễ 2 số
(OCR+rule ~0,44s, đầu-cuối ~0,87s). Mục 7: dHash từng ô shop.
Giao diện: badge neo shop/lõi, panel HUD/econ/comp/đồ/contested,
pill F6/F5 opacity/scale/nhớ layout, vẽ đè sàn 28 hex lật gương,
item_bench badge GHÉP TRƯỚC/GẮN/ẤN/?. SYSTEM_DECISION nguyên văn,
validator đủ. Chưa chứng minh: cổng cảnh báo Ấn sau 4-2 tường minh.
AUTO: thiếu toàn bộ (xem kết luận).

## Đánh giá code — chuẩn nhà máy
Điểm mạnh: fail-safe nhiều lớp, single-instance lock, GameExitMonitor,
stale dim 15s, trust stamp, zip-slip guard, model SHA-256,
cache atomic, test khóa kiến trúc.
P1 vận hành:
1. Tải llama-server.exe không kiểm hash/chữ ký (model thì có).
2. Không log có cấu trúc: 92 print, 47 except pass nuốt lặng.
3. Không watchdog: watcher chết lặng thì overlay hiện data cũ.
4. Hàm UI `_run_v16_pyside6` 1.807 dòng, phức tạp 262 — rủi ro
   regression lớn nhất; state_box dùng chung không khóa.
5. Cấu hình rải trong code (ngưỡng/poll/tọa độ/URL cứng).
P2: keyboard hook fallback WH_KEYBOARD_LL; ThreadPool tạo/hủy mỗi
lần đọc; capture_and_read 413 dòng trộn pipeline; test 1 file
6.457 dòng; README 116KB/AGENT 47KB trong gói chạy.
Hiệu suất: điểm nóng đã tối ưu đúng chỗ (rec-only ONNX, OCR memo,
ROI poll, skip augment khi shop mở, template song song); thiếu số đo
dài hạn CPU/RAM/trigger giả.

## Định hướng phát triển — tiêu chuẩn tự động nhà máy

Nguyên tắc: ổn định trước tính năng; mọi vòng lặp có heartbeat,
mọi lỗi có log + đường lui, mọi ngưỡng nằm trong config,
mọi bản phát hành có checksum khớp và số đo kèm theo.

### Giai đoạn A — Vận hành chuẩn nhà máy (làm trước)
1. Log JSON xoay vòng theo ngày: mỗi vòng OCR một dòng
   (stage, ms từng bước, nguồn, cảnh báo, skip_counts).
2. Watchdog: heartbeat watcher/overlay/LLM, tự restart thành phần
   chết, panel hiện "mất nguồn" rõ thay vì data cũ.
3. config.toml duy nhất có schema: ngưỡng hash, poll, cooldown,
   tọa độ, URL, giới hạn auto; sai config thì báo và dùng mặc định.
4. Ghim phiên bản + SHA-256 llama-server.zip, lệch là từ chối chạy.
5. Tách `_run_v16_pyside6`: window/controller/state store có khóa.
6. Sửa README checksum, bỏ q11/q12 khỏi gói, SESSION_REPORT kèm số đo.
Cổng A: soak test giả lập poll 1 giờ không rò handle/RAM tăng <10%,
watcher bị giết thì tự hồi trong 5 giây, log truy được mọi trigger.

### Giai đoạn B — Hiệu suất đo được
1. Pool dùng chung vòng đời dài, giới hạn worker theo nhân CPU.
2. Tách capture_and_read thành pipeline có timing từng bước.
3. Bộ đo chuẩn trong app: CPU idle/giao tranh, ms/poll, RAM,
   trigger giả/trận, độ trễ đầu-cuối; xuất diagnostics JSON.
Cổng B: CPU giao tranh <2%, RAM <300MB sau 1 giờ, đầu-cuối <0,9s
trung bình, 0 trigger giả trong 25 giây giao tranh.

### Giai đoạn C — Quyết định AUTO
Chờ Nguyễn xác nhận việc gỡ auto. Nếu giữ auto: xây lại sau
feature flag, dry-run trước, dừng khẩn, trần hành động/vòng,
chỉ bấm khi foreground + state khớp, log mọi hành động;
SendInput bị Vanguard chặn thì ghi nhận giới hạn, không vòng qua
bằng driver/kernel. Nếu bỏ auto: xóa tuyên bố mơ hồ, chốt
read-only chính thức trong đề bài.
Cổng C: dry-run 3 trận 0 lệch ô trước khi bấm thật tài khoản phụ.

### Giai đoạn D — Chức năng thêm/bớt
Thêm: board theo level, scout matchup kế, hover-card, power score,
gợi ý 2–3 phương án, diagnostics JSON từng trường, cổng Ấn sau 4-2
tường minh, Gate 0 Overwolf GEP.
Bớt: tab Log AI nếu rối, --classic/--allow-remote-server giữ opt-in
mặc định tắt, tài liệu nghiên cứu khỏi gói chạy.
Mỗi chức năng mới kèm test + số đo, không thêm khi cổng A/B chưa đạt.

## Phản biện Gemini (Neon, Cao) 13/12/2026 — điểm chốt thêm
- Lỗi SendInput 87 nhiều khả năng bug ctypes struct INPUT thiếu
  padding (cbSize != 40 byte trên Win64), không phải Vanguard
  (Vanguard lọc LLMHF_INJECTED, hiếm trả 87). Tuyên bố "Nguyễn đã
  chốt gỡ auto" trong AGENT.md chưa xác nhận, phải sửa theo sự thật.
- Đóng băng tính năng, 3 giai đoạn: v1.6.6 cầm máu (ThreadPool dùng
  chung, SHA-256 llama-server, build_release.py tự checksum);
  v1.6.7 diệt 47 except pass + AST test khóa, AppConfig tập trung,
  mổ hàm UI thành State/Controller/View; v1.6.8 watchdog + circuit
  breaker (3 restart/5 phút rồi hạ F9), fail-safe 4 trạng thái
  GREEN/YELLOW/GRAY/RED, soak 6 giờ + fault injection.
- Cổng đo: CPU giao tranh <1,5%, burst OCR <18% trong <350ms,
  E2E p50 <0,75s p95 <1,10s, RAM nền <250MB tăng <15MB/6 giờ,
  phục hồi tiêm lỗi <3s, except pass = 0, phức tạp hàm ≤15.
- Bớt: contested khi không có data lobby thật (giữ nếu scout có
  dấu thời gian), hex sàn tắt mặc định/chỉ hiện khi giữ phím,
  Tk chỉ hộp lỗi khẩn. Thêm: health pill, phím xuất hộp đen
  diag zip, fixture offline test không cần sync, build_release.

## Quyết định AUTO — Nguyễn chốt 13/12/2026 20:33
Chốt read-only, bỏ AUTO vì rủi ro HWID Vanguard. Giữ test khóa
read-only, sửa mô tả AGENT.md thành quyết định này kèm ngày,
không dựa lý do SendInput lỗi 87 chưa kiểm chứng. Giai đoạn C
AUTO trong định hướng trên hủy bỏ.
