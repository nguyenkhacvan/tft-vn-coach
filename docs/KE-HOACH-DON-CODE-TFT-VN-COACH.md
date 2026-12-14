# Kế hoạch dọn code TFT VN Coach — gọn, tối ưu, dễ update

**Trạng thái gốc:** v1.6.5 · 16.380 dòng Python + 6.457 dòng test · 206/206 test PASS
**Tài liệu liên quan:** `HUONG-DAN-FIX-CAI-TIEN-CHI-TIET.md` (kế hoạch này là lớp quản trị code đi kèm, không thay thế)
**Chốt của chủ dự án (14/12/2026):** read-only, bỏ AUTO; dùng Overwolf GEP làm nguồn dữ liệu bàn chính, jcc_s18 dự phòng; bỏ qua ràng buộc giấy phép repo mẫu nhưng không copy nguyên khối gây bug ngầm; tính năng mới làm cuối cùng.

---

## 1. Vì sao code rác — chẩn đoán v1.6.5

Code không rác vì viết dở, mà vì **update chồng tính năng mà không dọn**:

| Triệu chứng đo được | Nguyên nhân |
|---|---|
| Hàm UI `_run_v16_pyside6` 1.807 dòng, độ phức tạp 262 | Mỗi bản thêm widget/tab vào cùng một hàm |
| 92 `print`, 47 `except: pass` | Thêm đường chạy mới, lỗi bị nuốt cho "chạy được trước" |
| Config rải trong code | Mỗi tính năng tự khai hằng số tại chỗ |
| Tab Log AI, drawer 6 tab, UI Tk dự phòng còn tồn tại | Tính năng cũ không ai dùng nhưng không ai xóa |
| 16.380 dòng cho một overlay | Cộng tính năng liên tục, không có phiên bản nào chỉ để dọn |

Hệ quả: sửa một chỗ dễ vỡ chỗ khác, update chậm dần, bug khó truy vì log không có cấu trúc. Phần cứng **không** phải vấn đề: OCR+rule ~0,44s/vòng, đầu-cuối ~0,87s, RAM nền dự kiến <250MB (không tính LLM) — máy i5-10400F/16GB gánh thoải mái. Đây là rác bảo trì, không phải rác hiệu năng.

**Nguyên tắc sửa gốc:** từ nay mỗi phiên bản phải **xóa ít nhất một thứ thừa** trước khi được cộng tính năng mới.

---

## 2. Nguyên tắc kiến trúc đích

### 2.1 Ranh giới module — một module một trách nhiệm

```
tft_vn_coach/
  capture/     chụp màn hình, ROI, dHash — không biết gì về tướng
  ocr/         đọc shop/HUD/lõi/túi đồ — đầu ra là dữ liệu thô có độ tin cậy
  datasource/  GEP reader | OCR fallback — cùng một giao diện GameState
  state/       GameState chuẩn hóa, sanity check, máy trạng thái mua/bán
  rules/       gợi ý tất định (shop label, verdict) — không gọi LLM
  llm/         phân tích sâu ngoài đường nóng, validator bắt buộc
  ui/          State / Controller / View tách riêng — View không chứa logic
  platform/    pool, logbook, watchdog, config, diag
```

Luật cứng: module tầng dưới không import tầng trên; UI chỉ nhận `GameState` đã chuẩn hóa, không tự OCR; rules không chạm capture. Sửa OCR không được phép chạm UI — nếu phải chạm, ranh giới đã sai.

### 2.2 DataSource — một giao diện, hai nguồn

GEP sống thì lấy board/bench/items/shop/gold/health từ GEP; GEP chết thì rơi về OCR. Cả hai cùng xuất `GameState`. Thêm nguồn mới (jcc_s18, ONNX từng ô) chỉ là thêm một adapter, không sửa rules/UI. Đây là điều kiện để Gate 0 thất bại cũng không phải viết lại.

### 2.3 AppConfig — cấu hình một chỗ

Một `AppConfig` duy nhất, thứ tự nạp bất biến: mặc định trong code → `user_config.json` → CLI. Cấm hằng số cấu hình rải rác; test AST quét số ma thuật ngoài `config.py`. Mặc định an toàn: hex sàn tắt, contested ẩn khi chưa scout, cờ thử nghiệm tắt.

### 2.4 Dữ liệu tách khỏi code

Tướng/đồ/comp/lõi/tộc hệ nằm file JSON theo patch (`data/patch-19.1c/`), code không hardcode tên hay chỉ số. Set/patch mới = thay thư mục dữ liệu + chạy test dữ liệu, không sửa logic. Mỗi file dữ liệu có `schema_version` và test kiểm tra đủ trường.

### 2.5 Xóa thay vì cộng

- Mỗi phiên bản ghi rõ mục **"Đã xóa"** trong changelog; không có mục này thì chưa được thêm tính năng.
- Tính năng ít dùng: tắt sau cờ một bản, bản sau xóa hẳn nếu không ai bật lại.
- Code chết bị test AST/coverage chỉ mặt: hàm không được gọi từ entry point nào thì xóa, không để "phòng khi cần".

### 2.6 Test khóa hành vi

206 test hiện tại là lưới an toàn, không phải trang trí. Mỗi fix thêm test hồi quy từ log/ảnh trận thật; mỗi module mới kèm test của nó. Test đỏ = dừng phiên, không "sửa test cho xanh" trừ khi hành vi thay đổi có chủ đích và ghi vào changelog.

### 2.7 Cờ tính năng (feature flags)

Tính năng mới vào sau cờ tắt mặc định, bật thử trên máy chủ dự án một bản, ổn mới bật mặc định, bản sau nữa mới gỡ cờ. Không bao giờ để tính năng chưa kiểm chứng chạy mặc định cho mọi người.

---

## 3. Kế hoạch theo phiên — khớp hướng dẫn fix hiện có

Một phiên Antigravity = một phiên bản. Không giao cả lộ trình trong một phiên.

### Gate 0 — Probe GEP độc lập (thực hiện ở v1.6.9, sau v1.6.6–v1.6.8)

- Dựng `tools/gep_probe/` riêng, **không chạm code coach**, HARD STOP sau khi bàn giao probe.
- `setRequiredFeatures()` retry mỗi 1–2s; log `getRunningGameInfo()` tránh kết luận oan khi GameID khác 28164.
- Một trận tài khoản phụ tới 4-2, log JSONL + 4–5 ảnh đối chiếu timestamp.
- **Phán quyết:** có board + bench + items → GEP là nguồn chính; chỉ có gold/hp/stage/store → coi như chết, chuyển nhánh jcc_s18 (thanh máu/chevron/đồ gắn đo lại trên ảnh client PC UE5 + máy trạng thái mua/bán chỉ làm tín hiệu phụ).
- Dọn code ở bước này: không. Gate 0 chỉ trả lời câu hỏi nguồn dữ liệu.

### v1.6.6 — Cầm máu (phiên đầu tiên)

- ThreadPool dùng chung: pool OCR riêng 2–4 worker tách khỏi LLM, mỗi worker tự mở `mss` (threading.local), `reset_pool` có khóa.
- Ghim SHA-256 cho zip + exe + DLL lõi của llama-server; không bao giờ bịa hash.
- `build_release.py`: checksum ghi ra `RELEASE_SHA256.txt` **ngoài** zip; kiểm tra `.bat` ASCII+CRLF, UTF-8 không BOM, không file rác, giải nén sạch chạy test+demo offline.
- Mặc định an toàn + cờ tính năng tắt sẵn.
- AST ratchet: trần `except: pass` ≤47, chỉ được giảm, không được tăng.
- Chưa thêm DataSource ở bản này.
- **Đã xóa:** file rác trong gói phát hành, mặc định nguy hiểm.

### v1.6.7 — Dọn nền và phẫu thuật UI (phiên dọn chính)

- Log JSONL xoay vòng 3×5MB, mỗi vòng OCR một dòng có stage/ms/cảnh báo; thay toàn bộ 92 `print`.
- Diệt 47 `except: pass` về **0**; test AST cấm bare except và `Pass/Ellipsis/Continue/Return` không log.
- Gom `AppConfig` một chỗ; tách dữ liệu patch ra JSON.
- Mổ `_run_v16_pyside6` 1.807 dòng thành State/Controller/View; mỗi hàm độ phức tạp ≤15.
- Chưa thiết kế DataSource ở bản này: Gate 0 ở v1.6.9, DataSource + StateStore làm sau phán quyết Gate 0 (v1.6.9) để tránh viết khung trừu tượng hai lần.
- Phím giữ soi hex qua RegisterHotKey + QTimer 50ms GetAsyncKeyState, không hook bàn phím toàn cục.
- **Đã xóa:** tab Log AI, drawer 6→3 tab, UI Tk rút thành hộp báo lỗi, contested/hex mặc định tắt.

### v1.6.8 — Vận hành chuẩn nhà máy

- Watchdog heartbeat: thread chết thì khởi động lại ≤3 lần/5 phút; thread treo thì circuit-break về YELLOW + ghi stack `WATCHER_HUNG`, không nhân bản zombie; `ocr_lock.acquire(timeout=3.0)` ở mọi nơi.
- Fail-safe 4 trạng thái GREEN/YELLOW/GRAY/RED hiện trên pill kèm độ trễ ms.
- Hộp đen diag một phím: log + config + ảnh đã che tên + RAM/threads/handles, xuất <2s.
- Soak nén ≥2.000 vòng + tiêm lỗi trong phiên; soak 6 giờ trên máy chủ dự án trước khi gắn tag.
- **Đã xóa:** đường chạy dự phòng không còn dùng sau khi watchdog chứng minh được.

### v1.6.9+ — Tính năng mới, cuối cùng

Thứ tự: board theo level + nút "vì sao" → nhịp mất máu/đồng hồ kinh tế/chế độ khẩn cấp HP thấp → badge GIỮ HỘ/FLEX, verdict GHÉP NGAY/CHỜ → hướng comp 2-1 → tổng kết sau trận → scout một chạm (cuối cùng, người chơi tự xoay). Mỗi tính năng: sau cờ, kèm test, kèm mục "Đã xóa" tương ứng. Không khẳng định bàn 3D khi nguồn dữ liệu chưa chứng minh.

---

## 4. Chỉ tiêu đo — cổng nghiệm thu từng phiên

| Chỉ tiêu | v1.6.5 hiện tại | Mục tiêu | Phiên đạt |
|---|---|---|---|
| Độ phức tạp hàm tối đa | 262 | ≤15 | v1.6.7 |
| Hàm dài nhất | 1.807 dòng | ≤120 dòng | v1.6.7 |
| `except: pass` | 47 | 0 (ratchet giảm dần) | v1.6.7 |
| `print` trong code chạy | 92 | 0 (log JSONL thay thế) | v1.6.7 |
| LOC Python | 16.380 | giảm ròng mỗi bản dọn; tính năng mới phải kèm xóa tương đương | mọi bản |
| Test | 206 PASS | không giảm số test xanh; fix nào cũng thêm hồi quy | mọi bản |
| CPU giao tranh | chưa đo chuẩn | <1,5% | v1.6.6 |
| Burst OCR | ~0,44s/vòng | <18% CPU, <350ms | v1.6.6 |
| Latency đầu-cuối | ~0,87s | p50 <0,75s, p95 <1,10s | v1.6.7 |
| RAM nền (không LLM) | chưa đo chuẩn | <250MB, tăng <15MB/6h soak, ΔThreads = 0 | v1.6.8 |
| Phục hồi lỗi | thủ công | <3s, tự về trạng thái an toàn | v1.6.8 |
| Trigger giả giao tranh | — | 0 | mọi bản |

Số đo phải ghi trong SESSION_REPORT kèm cách đo; không ghi số không đo được.

---

## 5. Quy trình update — để rác không tích lại

1. **Một phiên một phiên bản.** Prompt khởi động ghi rõ phạm vi, vùng cấm sửa, cổng nghiệm thu. Antigravity không tự mở rộng phạm vi; phát hiện việc ngoài phạm vi thì ghi vào SESSION_REPORT mục "Đề xuất", không tự làm.
2. **SESSION_REPORT bắt buộc 5 mục:** đã làm gì, đã xóa gì, số đo trước/sau, test kết quả, rủi ro còn lại. Thiếu mục là chưa bàn giao.
3. **build_release tự kiểm:** checksum ngoài zip, giải nén sạch chạy test+demo offline, không file rác, `.bat` ASCII+CRLF.
4. **Changelog từng bản** trong `docs/CHANGELOG.md`, gồm mục "Đã xóa" riêng. README giữ gọn chuyên nghiệp, chi tiết dồn vào `docs/`.
5. **Soak trước tag:** bản vận hành (v1.6.8) soak 6 giờ máy thật; bản thường soak nén + tiêm lỗi.
6. **Kiểm định độc lập:** NyX chạy lại test/demo trên gói bàn giao, đối chiếu SESSION_REPORT, thảo luận Gemini cho việc code, bất đồng giải quyết bằng kiểm chứng thật — rồi mới mở phiên bản tiếp theo.
7. **Dữ liệu patch tách nhịp:** patch game mới chỉ cập nhật thư mục dữ liệu + test dữ liệu, không chờ phiên bản code.

---

## 6. Repo mẫu lấy ý tưởng

Bỏ qua ràng buộc giấy phép theo chốt chủ dự án, nhưng **lấy ý tưởng/kiến trúc, không copy nguyên khối** — code lạ kéo theo bug ngầm và làm mất tính gọn đang dọn.

| Repo | Link | Lấy gì | Áp vào đâu |
|---|---|---|---|
| Amberstone — Remus3 | https://github.com/Remus3/Amberstone | Tiến trình đọc GEP tách riêng nuôi coach, coach không phụ thuộc Overwolf trực tiếp | Gate 0 probe + DataSource |
| jcc_s18 — zhansan379 | https://github.com/zhansan379/jcc_s18 | Module `board_units` độc lập: thanh máu mint, chevron sao, khớp đồ 3 đặc trưng (0,42 NCC + 0,30 HSV + 0,28 khối) | Nhánh dự phòng đọc bàn; đo lại ngưỡng trên client PC UE5 |
| TFT-Copilot — ZhongliangGuo | https://github.com/ZhongliangGuo/TFT-Copilot | ONNX phân loại từng ô sàn cố định thay YOLO toàn khung — nhẹ CPU, ít nhầm vị trí | Nâng cấp tên tướng khi jcc_s18 chưa đủ; huấn luyện lại Set 19 |
| TFT-Hextech-Helper — WJZ-P | https://github.com/WJZ-P/TFT-Hextech-Helper | Kiến trúc thị giác thuần quy mô lớn đang hoạt động mạnh, cách tổ chức nhận diện | Tham khảo tổ chức module nhận diện; chỉ tiếng Trung, không dùng thẳng |
| TFT-OCR-BOT — jfd02 | https://github.com/jfd02/TFT-OCR-BOT | Máy trạng thái Arena theo dõi tướng qua mua/bán/di chuyển, tọa độ 28 ô cố định | Tín hiệu phụ cho tên tướng; cảnh giác trôi trạng thái sau đi chợ/mở hòm/roll nhanh |
| JinChanChanTool — XJYdemons | https://github.com/XJYdemons/JinChanChanTool | Cấu trúc README chuyên nghiệp, lớp highlight overlay | Trình bày repo/docs; đã áp cho README hiện tại |
| TFT-Companion (HexForge) — hungp1601 | https://github.com/hungp1601/TFT-Companion | Kỷ luật read-only, tracker từng vòng, OCR tiếng Việt Set 19 | Chuẩn hành vi read-only; macOS nên chỉ tham khảo ý tưởng |

---

## 7. Tóm tắt một dòng mỗi phiên

v1.6.6 cầm máu hiệu năng/đóng gói → v1.6.7 dọn nền, mổ UI, diệt nuốt lỗi → v1.6.8 vận hành tự phục hồi → v1.6.9 Gate 0 trả lời nguồn dữ liệu rồi mới thêm tính năng, mỗi bản xóa một thứ thừa và đo bằng số.

## Siết kế hoạch sau phản biện Gemini 14/12/2026 — bắt buộc
- Golden Snapshot Test trước khi mổ code: khóa state → panel/shop
  labels + config mặc định.
- Dependency DAG một chiều có test: state/rules cấm import
  PySide6/mss/cv2/requests.
- Lifecycle tắt sạch một điểm: hủy hotkey → dừng watcher → đóng
  pool → tắt llama-server → flush log. Tương thích ngược
  config_regions.json và cờ CLI cũ.
- Repo mẫu chỉ mở ở v1.6.9+, không đưa vào phiên dọn v1.6.6–1.6.8.
- Chỉ tiêu sửa: print=0 trong package, CLI được print; RAM <350MB
  không tính llama, ΔRAM <15MB/6h; OCR+rule p50 <0,45s, E2E OCR
  <1,0s, GEP <0,25s; LOC giảm ròng chỉ phiên cắt tính năng;
  hàm tối đa 5–6 tham số rời.
- Thứ tự ít regression: xóa tính năng thừa trước → Golden Snapshot
  → AppConfig/dữ liệu JSON → tách lõi state/rules → mổ UI View →
  dọn except/print theo module; DataSource sau phán quyết Gate 0;
  phân loại từng except pass, không diệt cơ học.

## Cập nhật thứ tự — Nguyễn chốt 14/12/2026 chiều
Gate 0 test GEP chuyển về v1.6.9. Dọn code và vận hành
v1.6.6–v1.6.8 làm trước, GEP/tính năng mới cuối cùng.
