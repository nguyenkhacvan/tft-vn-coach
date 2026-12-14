# Hướng dẫn fix và cải tiến TFT VN Coach — chi tiết chuyên môn

Phiên bản nền: v1.6.5 (test 206/206 PASS). Mục tiêu: chuẩn vận hành
phần mềm tự động công nghiệp — ổn định, hiệu suất đo được, lỗi truy
vết được, tự khôi phục. Đóng băng tính năng mới tới hết v1.6.8.
Read-only tuyệt đối, không AUTO.

Thứ tự bắt buộc: v1.6.6 → v1.6.7 → v1.6.8, mỗi phiên qua cổng
nghiệm thu mới sang phiên sau. Cuối mỗi phiên: zip + SESSION_REPORT
riêng ngoài zip kèm số đo thật.

---

## v1.6.6 — Cầm máu hiệu năng và bảo mật thực thi

### 1. ThreadPool dùng chung vòng đời ứng dụng

Hiện trạng: `ThreadPoolExecutor` tạo/hủy mỗi lần đọc shop/templates/
metatft (`vision.py:1208`, `templates.py:324`, `metatft.py:945`) gây
dội CPU, phân mảnh RAM, rò handle Windows.

```python
# tft_vn_coach/pool.py
from concurrent.futures import ThreadPoolExecutor
import os

_pool: ThreadPoolExecutor | None = None

def get_pool() -> ThreadPoolExecutor:
    global _pool
    if _pool is None:
        workers = max(2, min(8, (os.cpu_count() or 4) - 1))
        _pool = ThreadPoolExecutor(max_workers=workers,
                                   thread_name_prefix="coach")
    return _pool

def shutdown_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None
```

Thay mọi `with ThreadPoolExecutor(...) as ex:` bằng `get_pool().submit(...)`,
gọi `shutdown_pool()` ở đường thoát chính trong `main.py`.
Cổng: ΔThreads == 0 qua 100 chu kỳ đọc liên tiếp.

### 2. Ghim phiên bản + SHA-256 llama-server

Hiện trạng: `llm_setup.py:144-186` tải asset mới nhất từ GitHub API
rồi chạy, không kiểm hash (model thì có).

```python
LLAMA_TAG = "b0000"            # điền tag đã kiểm duyệt
LLAMA_ZIP_SHA256 = "..."       # hash zip tải về
LLAMA_EXE_SHA256 = "..."       # hash llama-server.exe sau giải nén

def verify_sha256(path: Path, expected: str) -> bool:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == expected
```

Sai hash: xóa file, ghi log, lùi chế độ MetaTFT-only, không chạy.
Repo mẫu: cách ghim version + hash của hexlens (cache atomic/seed).

### 3. build_release.py — đóng gói tự động

```python
# tools/build_release.py: một lệnh làm toàn chuỗi
# 1. static gate: AST cấm except: pass mới, phức tạp hàm
# 2. chạy tests/test_all.py --offline trên fixture đóng gói sẵn
# 3. đóng zip loại runtime/cache/model/log
# 4. tính SHA-256/MD5, tự ghi vào README + file .sha256 đi kèm
# 5. giải nén vào thư mục sạch, chạy lại test nghiệm thu
```

Cấm sửa checksum bằng tay. Fixture offline: đóng gói cache mẫu tối
thiểu để test xanh 100% không cần `--sync` mạng.

### 4. Mặc định an toàn

- Hex sàn tắt mặc định (`hex_floor = False`); phím giữ soi để v1.6.7.
- Contested chỉ hiện khi có scout kèm dấu thời gian; chưa scout ẩn.
- `--classic`, `--allow-remote-server` opt-in tắt, bỏ khỏi hướng dẫn.
- Gói chạy chỉ hướng dẫn ngắn; tài liệu dev ở `docs/`.
- Test khóa 4 mặc định trên.

Cổng v1.6.6: build_release checksum khớp 100%, test offline sạch
không sync, sai hash llama bị từ chối (có test giả lập),
ΔThreads == 0, mặc định an toàn đúng.

---

## v1.6.7 — Dọn nền và phẫu thuật UI

### 5. Diệt 47 `except: pass` + log JSONL có cấu trúc

```python
# tft_vn_coach/logbook.py
import json, logging
from logging.handlers import RotatingFileHandler

def setup_logging(path="logs/coach.jsonl"):
    handler = RotatingFileHandler(path, maxBytes=5_000_000,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(JsonFormatter())
    log = logging.getLogger("coach")
    log.addHandler(handler); log.setLevel(logging.INFO)
    return log

# mỗi vòng OCR một dòng:
# {"ts":..., "lvl":"INFO", "mod":"watcher", "cycle_id":123,
#  "event":"ocr_done", "stage":"3-2", "latency_ms":412}
```

Bắt ngoại lệ cụ thể (`TimeoutError`, `OSError`, `ValueError`),
ghi mã lỗi, giữ `deque(maxlen=100)` sự kiện gần nhất cho hộp đen.
AST test trong `tests/test_all.py` FAIL nếu còn `except: pass`.
Repo mẫu: diagnostics của smart-tft-companion.

### 6. AppConfig tập trung

```python
# thứ tự nạp bất biến: defaults -> user_config.json -> CLI
@dataclass
class AppConfig:
    poll_ms: int = 200          # kiểm biên [150, 2000]
    hash_threshold: int = 6
    hex_floor: bool = False
    config_version: int = 1
```

Rút ngưỡng hash/poll/cooldown/ROI/màu/timeout khỏi code. Config hỏng:
sao lưu `.bad`, nạp mặc định, cờ vàng trên UI, không crash.

### 7. Mổ hàm UI 1.807 dòng

`overlay_v16._run_v16_pyside6` (phức tạp 262) tách tối thiểu:
`OverlayState` (dữ liệu thuần, test không cần Qt), `OverlayController`,
`PanelView`, `ShopBadgeView`, `HexBoardView`. StateStore có khóa,
chỉ lưu lịch sử thô (stage, hp, gold, level, ts) — chưa viết rule mới.
Cùng lúc: bỏ tab Log AI, drawer 6 tab còn 3, Tk chỉ hộp lỗi <80 dòng,
lắp phím giữ soi hex, Rule là verdict chính, LLM F8 chỉ khi bấm hỏi.

Cổng v1.6.7: không hàm UI >120 dòng/phức tạp >15, `except: pass == 0`,
State/Config test độc lập không import PySide6, 1 trận tài khoản phụ
giữ phím soi hex không kẹt khi Alt-Tab.

---

## v1.6.8 — Vận hành chuẩn nhà máy

### 8. Watchdog + circuit breaker

```python
# watcher cập nhật heartbeat mỗi chu kỳ poll
self.last_heartbeat = time.monotonic()

# supervisor kiểm mỗi 2s
if time.monotonic() - watcher.last_heartbeat > 5:
    log.warning("WATCHER_RESTART")
    restart_watcher()  # lock.acquire(timeout=3.0)
# tối đa 3 restart / 5 phút, quá ngưỡng ngắt cầu dao -> F9 thủ công
```

### 9. Fail-safe 4 trạng thái

GREEN đầy đủ · YELLOW suy giảm (mất LLM/cache lệch/cầu dao ngắt) ·
GRAY chờ (ngoài cửa sổ TFT, CPU ~0%) · RED lỗi (lệch DPI/ONNX hỏng,
ngừng suy luận). Đèn trạng thái + độ trễ ms trên pill.

### 10. Hộp đen diag + soak test

Phím xuất `diag_<ts>.zip`: 100 dòng log gần nhất + config + ảnh chụp
đã che tên + RAM/threads/handles, dưới 2 giây.
Soak 6 giờ ≥10.000 chu kỳ ảnh thật + fault injection (kill
llama-server, ném lỗi OCR, hỏng config, cắt mạng, đổi độ phân giải).

Cổng v1.6.8: tiêm lỗi phục hồi GREEN/YELLOW <3s, 0 crash/deadlock;
RAM tăng <15MB/6 giờ, ΔThreads == 0, handles ≤10, CPU giao tranh
<1,5%, độ trễ đầu-cuối p95 <1,10s.

---

## v1.6.9+ — Tính năng người dùng (sau cổng v1.6.8)

Thứ tự: board theo level + nút "vì sao" → nhịp mất máu/đồng hồ
kinh tế/chế độ khẩn cấp → badge GIỮ HỘ/FLEX + GHÉP NGAY/CHỜ →
hướng comp 2-1 → tổng kết sau trận. Scout một chạm hoãn cuối:
người chơi tự xoay nhà, không tự bấm phím, không khẳng định bàn 3D
khi chưa có nguồn dữ liệu. Mỗi đợt tối đa 1 nhóm tính năng, không
đội độ trễ p95 quá +50ms, kèm test hồi quy trên log trận thật.
Chi tiết: `docs/CHUC-NANG-THEO-NGUOI-DUNG.md`.

## Repo mẫu tham khảo theo vấn đề

| Vấn đề | Repo mẫu | Lấy gì |
|---|---|---|
| Túi trang bị | zhansan379/jcc_s18 `item_bench.py` | lưới 9 hàng, ô trống theo bão hòa, khớp 3 đặc trưng |
| Tier lõi + matcher mờ | hexlens | MetaTFT augments_tiers, Levenshtein+Dice |
| Vẽ đè sàn/badge | JinChanChanTool, TFTSense | viền sáng mục tiêu, bong bóng ô hex |
| Panel/directive | BrickComp, smart-tft-companion, HamieXD | tab, lý do bằng số, hàng đợi đồ |
| Kỷ luật 1 liếc | Amberstone | 1 cảnh báo nổi bật, widget độc lập |
| Cache/diagnostics | hexlens, smart-tft-companion | atomic ghi, seed fallback, JSON chẩn đoán |

## Luật cứng khi thực hiện

Read-only tuyệt đối; không bịa dữ liệu (`?` khi không chắc);
`SYSTEM_DECISION` nguyên văn; Python 3.12; .bat ASCII+CRLF;
không tự ghi quyết định chủ dự án; mỗi phiên kèm SESSION_REPORT
số đo thật; thảo luận code với Gemini trước/song song.

## Bổ sung sau phản biện Gemini 14/12/2026 — bắt buộc

1. **Pool:** mỗi worker tự mở `mss.mss()` hoặc `threading.local()`
   (dùng chung instance qua luồng sẽ lỗi srcdc trên Windows); tách
   `ocr_pool` 2–4 worker khỏi tác vụ mạng LLM; `reset_pool()` có khóa
   dọn giữa các test.
2. **Hash llama:** verify zip khi tải + bảng hash exe và DLL lõi
   (ggml*.dll, llama.dll) lúc khởi động; không tự bịa hash — đo thật
   từ release ggml-org hoặc script kiểm chứng online; llm_setup chỉ
   thư viện chuẩn.
3. **Phím giữ soi hex:** RegisterHotKey bắt nhấn xuống + QTimer 50ms
   kiểm `GetAsyncKeyState` nhả phím/mất focus/timeout 10s thì ẩn.
   Cấm WH_KEYBOARD_LL hook.
4. **Log xoay vòng Windows:** khóa chung với đóng gói diag, bắt
   PermissionError khi rollover, deque gắn trong logging.Handler.
5. **Watchdog:** `ocr_lock.acquire(timeout=3.0)` mọi nơi; thread chết
   mới restart, thread treo heartbeat thì ngắt cầu dao YELLOW +
   ghi WATCHER_HUNG kèm stack trace, không đẻ bản sao.
6. **AST test:** cấm bare except và khối except chỉ Pass/Ellipsis/
   Continue/Return không log. v1.6.6 khóa trần count <= 47,
   v1.6.7 hạ xuống 0.
7. **Giao việc từng phiên:** không giao gộp 4 phiên bản; mỗi phiên
   khóa đúng 1 phiên bản, qua kiểm định mới mở phiên sau. Repo mẫu
   chỉ đính kèm từ v1.6.9+.
8. **Soak:** Antigravity chạy nén ≥2.000 chu kỳ + fault injection;
   soak 6 giờ chạy trên máy Nguyễn trước khi gắn tag v1.6.8.
9. **build_release kiểm cứng:** .bat ASCII+CRLF, .py/.json UTF-8
   không BOM, không lọt file rác, giải nén sạch offline test+demo
   exit 0. Checksum zip ghi file RELEASE_SHA256.txt NGOÀI zip —
   ghi vào README trong zip sẽ luôn sai hash.
10. **Vùng cấm sửa mỗi phiên** và SESSION_REPORT 5 mục: file sửa +
    diff, test giải nén sạch, McCabe, bằng chứng sai hash, hạng mục
    chưa kiểm chứng trên Windows/client thật. Clean-room: chỉ đọc
    ý tưởng repo mẫu, không chép mã nguồn không giấy phép.

## Quyết định nguồn dữ liệu bàn — Nguyễn chốt 14/12/2026
Dùng Overwolf GEP làm nguồn dữ liệu bàn chính. Kiến trúc: tiến trình
đọc GEP nhỏ (app Overwolf tối thiểu, GameID 28164) nhận event
board_pieces/opponent_board_pieces/shop/bench/gold/health/roster,
gửi JSON qua localhost cho coach Python; lớp DataSource ưu tiên GEP,
GEP chết rơi về OCR. Không xây lại coach. Gate 0: test 1 trận tài
khoản phụ client VN, ghi log event, đối chiếu sống/một phần/chết
trước khi tích hợp sâu. Máy cần cài Overwolf chạy nền.
