# Hướng dẫn fix và cải tiến TFT VN Coach

**Bản giao Antigravity — 14/12/2026.** Nền: v1.6.5, test 206/206 PASS,
repo `nguyenkhacvan/tft-vn-coach`, Release v1.6.5 kèm model LLM.

## Mục lục

1. [Mục tiêu và nguyên tắc](#1-mục-tiêu-và-nguyên-tắc)
2. [Gate 0 — Test Overwolf GEP (thực hiện ở v1.6.9)](#2-gate-0--test-overwolf-gep-thực-hiện-ở-v169)
3. [Nhánh dự phòng — jcc_s18 đọc bàn 3D](#3-nhánh-dự-phòng--jcc_s18-đọc-bàn-3d)
4. [v1.6.6 — Cầm máu hiệu năng và bảo mật thực thi](#4-v166--cầm-máu-hiệu-năng-và-bảo-mật-thực-thi)
5. [v1.6.7 — Dọn nền và phẫu thuật UI](#5-v167--dọn-nền-và-phẫu-thuật-ui)
6. [v1.6.8 — Vận hành chuẩn nhà máy](#6-v168--vận-hành-chuẩn-nhà-máy)
7. [v1.6.9+ — Tính năng mới, làm cuối cùng](#7-v169--tính-năng-mới-làm-cuối-cùng)
8. [Repo mẫu tham khảo](#8-repo-mẫu-tham-khảo)
9. [Vùng cấm sửa và SESSION_REPORT](#9-vùng-cấm-sửa-và-session_report)

---

## 1. Mục tiêu và nguyên tắc

**Mục tiêu:** chuẩn vận hành phần mềm tự động công nghiệp — ổn định,
hiệu suất đo được, lỗi truy vết được, tự khôi phục — và nguồn dữ liệu
bàn 3D đáng tin. Thứ tự bắt buộc:

```text
v1.6.6 → v1.6.7 → v1.6.8 → v1.6.9 Gate 0 GEP + tính năng mới
```

- **Gate 0 GEP ở v1.6.9** (Nguyễn chốt 14/12/2026 chiều): dọn code
  và vận hành v1.6.6–v1.6.8 làm trước; tới v1.6.9 mới test GEP,
  được thì tích hợp, không được thì chuyển nhánh dự phòng jcc_s18.
  Không làm probe GEP trước v1.6.9.
- **Fix/cải tiến trước, tính năng mới cuối cùng.** Đóng băng tính
  năng mới tới hết v1.6.8.
- **Mỗi phiên khóa đúng một phiên bản.** Qua cổng nghiệm thu và
  kiểm định mới mở phiên sau; không giao gộp nhiều phiên bản.
- **Read-only tuyệt đối:** 0 SendInput/pyautogui/auto-click,
  0 OpenProcess/đọc bộ nhớ game. Chủ dự án chốt 13/12/2026 bỏ AUTO
  vì rủi ro HWID Vanguard.
- **Không bịa dữ liệu:** không đọc chắc thì hiện `?`/unknown.
- **Bỏ qua giấy phép repo mẫu** theo chốt chủ dự án 14/12/2026
  (dự án cá nhân) — lấy code dùng được, ghi nguồn trong SESSION_REPORT.
- Python 3.12 duy nhất; `.bat` ASCII + CRLF; `SYSTEM_DECISION`
  trong `coach.py` giữ nguyên văn.
- Không tự ghi quyết định của chủ dự án vào tài liệu khi chưa xác nhận.

---

## 2. Gate 0 — Test Overwolf GEP (thực hiện ở v1.6.9)

### 2.1 Vì sao GEP

GEP (Game Events Provider) của Overwolf là nguồn dữ liệu giữa trận
đầy đủ nhất: `board_pieces` (vị trí lưới, sao, trang bị, tộc hệ),
`opponent_board_pieces`, `shop_pieces`, bench, gold, health, level,
roster, round/stage, item/augment picks. Tài liệu chính thức ghi
`traits` chỉ có ở client TFT standalone UE5, GameID **28164** — dấu
hiệu GEP đã hỗ trợ client standalone. Chưa chứng minh trên client VN:
đó là việc của Gate 0. Máy người dùng cần cài Overwolf chạy nền.

### 2.2 Cách test — một trận tài khoản phụ

1. Viết app Overwolf tối thiểu (dev app, chưa cần duyệt phát hành):
   đăng ký GEP cho GameID 28164, `setRequiredFeatures` đầy đủ các
   feature TFT, lắng nghe `onNewEvents` + `onInfoUpdates2`.
2. Ghi mọi event ra file JSONL, mỗi dòng một event kèm timestamp:

```json
{"ts": 1797209000.123, "type": "info", "feature": "board",
 "key": "board_pieces", "value": "{...nguyên văn payload...}"}
```

3. Cài Overwolf, chạy app đọc event, vào **một trận tài khoản phụ**
   client VN 1920×1080 Borderless, chơi tới ít nhất stage 4-2
   (qua đủ vòng lõi 2-1/3-2/4-2 và vòng đi chợ).
4. Đối chiếu log với diễn biến trận thật: shop đổi, mua/bán, lên sao,
   ghép đồ, đổi vị trí, mất máu, đối thủ sắp gặp.
5. Nộp file log JSONL nguyên văn + bảng đối chiếu trong SESSION_REPORT.

### 2.3 Tiêu chí kết luận

| Kết quả | Tiêu chí | Hành động |
|---|---|---|
| **GEP sống** | board/shop/bench/gold/health cập nhật đúng và kịp thời suốt trận | Tích hợp theo §2.4 |
| **GEP một phần** | Có một số feature, thiếu board hoặc opponent | Dùng phần sống, phần thiếu rơi về OCR/jcc_s18, ghi rõ feature nào |
| **GEP chết** | Không nhận client VN, không event, hoặc sai lệch nặng | Bỏ GEP, chuyển §3, không cố vòng qua |

### 2.4 Kiến trúc tích hợp khi GEP sống

Không xây lại coach. Thêm hai thành phần:

```text
Overwolf GEP → app đọc event (tiến trình riêng)
             → JSON qua localhost (127.0.0.1, cổng cố định)
             → DataSource trong coach Python
             → rule / overlay / LLM như hiện tại
```

```python
# tft_vn_coach/datasource.py
class DataSource(Protocol):
    def snapshot(self) -> GameSnapshot | None: ...

class GepSource:      # ưu tiên 1: dữ liệu bàn/shop/bench từ GEP
    ...
class OcrSource:      # dự phòng: watcher/OCR hiện tại
    ...

def pick_source(gep: GepSource, ocr: OcrSource) -> DataSource:
    snap = gep.snapshot()
    if snap is not None and snap.age_s < 2.0:
        return gep
    return ocr        # GEP chết/mất nhịp: rơi về OCR, không treo
```

- Chuẩn hóa payload GEP về cùng `GameSnapshot` mà OCR đang tạo;
  rule/validator/overlay không đổi.
- Mất GEP giữa trận: chuyển OCR trong một chu kỳ, hiện trạng thái
  suy giảm YELLOW trên pill, ghi log.
- Chỉ nghe localhost, không mở cổng ra mạng ngoài.

**Cổng Gate 0:** file log một trận thật + bảng đối chiếu + kết luận
sống/một phần/chết có bằng chứng. Chưa qua cổng này, không tích hợp sâu.

---

## 3. Nhánh dự phòng — jcc_s18 đọc bàn 3D

Chỉ làm khi GEP chết hoặc thiếu board. Phương pháp
`zhansan379/jcc_s18` `core/board_units.py`, đọc bàn từ một ảnh chụp:

1. **Tìm thanh máu:** lọc pixel xanh mint, nối đoạn ngang, lọc kích
   thước/viền tối loại cỏ nền và thanh trạng thái. Mỗi thanh là một tướng.
2. **Đọc sao:** đếm pixel chevron trái thanh máu — bạc 2★, vàng 3★,
   còn lại 1★.
3. **Sàn/ghế chờ:** theo tọa độ dọc; vị trí quy về ô hex gần nhất
   (sàn VN đã hiệu chuẩn 28 ô, sai số ±0,5px).
4. **Đồ đã gắn:** tối đa 3 ô viền đen dưới thanh máu, khớp icon bằng
   hàm 3 đặc trưng sẵn có của `item_bench.py`
   (0,42 NCC xám + 0,30 histogram HSV + 0,28 khối 3×3, ngưỡng 0,55).
5. **Tên tướng:** jcc_s18 không đọc tên. Ghép máy trạng thái mua-bán
   kiểu `jfd02/TFT-OCR-BOT` (theo dõi shop mua/bán/di chuyển) +
   template ghế chờ; mất đồng bộ thì hiện `?`, đối chiếu định kỳ.

Hiệu chuẩn lại ngưỡng màu thanh máu/chevron trên client VN, đo độ
chính xác trên ít nhất 6 khung trận thật như túi đồ đã đạt 60/60.
Chỉ bật khi đạt ngưỡng; thanh máu bị che/hiệu ứng phủ thì báo unknown.
Hướng nâng cấp sau: phân loại ONNX từng ô sàn kiểu
`ZhongliangGuo/TFT-Copilot` huấn luyện Set 19.

---

## 4. v1.6.6 — Cầm máu hiệu năng và bảo mật thực thi

### 4.1 ThreadPool dùng chung

Hiện trạng: `ThreadPoolExecutor` tạo/hủy mỗi lần đọc
(`vision.py:1208`, `templates.py:324`, `metatft.py:945`) gây dội CPU,
phân mảnh RAM, rò handle Windows.

```python
# tft_vn_coach/pool.py
from concurrent.futures import ThreadPoolExecutor
import os, threading

_lock = threading.Lock()
_ocr_pool: ThreadPoolExecutor | None = None

def get_ocr_pool() -> ThreadPoolExecutor:
    global _ocr_pool
    with _lock:
        if _ocr_pool is None:
            workers = max(2, min(4, (os.cpu_count() or 4) - 1))
            _ocr_pool = ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="ocr")
        return _ocr_pool

def reset_pool() -> None:   # dọn sạch giữa các test
    global _ocr_pool
    with _lock:
        if _ocr_pool is not None:
            _ocr_pool.shutdown(wait=False, cancel_futures=True)
            _ocr_pool = None
```

Bẫy bắt buộc tránh:

- Mỗi worker tự mở `mss.mss()` hoặc giữ trong `threading.local()`;
  dùng chung instance qua luồng sẽ lỗi `srcdc` trên Windows.
- Pool OCR riêng khỏi tác vụ mạng LLM: vài yêu cầu F8 timeout không
  được chiếm slot làm tắc watcher.
- `shutdown(cancel_futures=True)` không ngắt task đang chạy;
  `reset_pool()` có khóa để test không văng `RuntimeError`.

Cổng: ΔThreads == 0 qua 100 chu kỳ đọc liên tiếp.

### 4.2 Ghim phiên bản + SHA-256 llama-server

Hiện trạng: `llm_setup.py:144-186` tải asset mới nhất rồi chạy,
không kiểm hash.

```python
LLAMA_TAG = "b0000"          # tag đã kiểm duyệt, đo thật
LLAMA_ZIP_SHA256 = "..."     # hash zip khi tải
LLAMA_FILE_SHA256 = {        # hash exe + DLL lõi lúc khởi động
    "llama-server.exe": "...",
    "ggml.dll": "...", "llama.dll": "...",
}

def verify_sha256(path: Path, expected: str) -> bool:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == expected
```

- Verify zip khi tải và exe + DLL lõi lúc khởi động; sai hash: xóa
  file, ghi log, lùi MetaTFT-only, không chạy.
- Không tự bịa hash: đo thật từ release ggml-org/llama.cpp hoặc
  script kiểm chứng online ở bước chuẩn bị.
- `llm_setup.py` chỉ dùng thư viện chuẩn (hashlib, zipfile, urllib).

### 4.3 build_release.py — đóng gói tự động

Một lệnh làm toàn chuỗi, cấm sửa checksum bằng tay:

1. Static gate: AST khóa trần `except: pass` count ≤ 47 (chặn thêm
   mới), phức tạp hàm, `.bat` ASCII+CRLF, `.py`/`.json` UTF-8 không BOM.
2. Test offline trên fixture đóng gói sẵn — xanh 100% không cần
   `--sync` mạng.
3. Đóng zip loại runtime/cache/model/log/file rác
   (`__pycache__/`, `llama/`, `*.gguf`, `debug_crops/`, `diag_*.zip`,
   `*.log`, `user_config.json`).
4. Checksum ghi `RELEASE_SHA256.txt` **ngoài zip** — ghi vào README
   nằm trong zip sẽ luôn sai hash vì sửa README làm đổi hash zip.
5. Giải nén thư mục sạch, chạy lại test + demo nghiệm thu exit 0.

### 4.4 Mặc định an toàn

- Hex sàn tắt mặc định; phím giữ soi để v1.6.7.
- Contested chỉ hiện khi có scout kèm dấu thời gian; chưa scout ẩn.
- `--classic`, `--allow-remote-server` opt-in tắt, bỏ khỏi hướng dẫn.
- Test khóa các mặc định trên.

**Cổng v1.6.6:** checksum khớp 100%, test offline sạch không sync,
sai hash llama bị từ chối (có test giả lập), ΔThreads == 0,
mặc định an toàn đúng, AST khóa trần ≤ 47.

---

## 5. v1.6.7 — Dọn nền và phẫu thuật UI

### 5.1 Log JSONL + diệt 47 `except: pass`

```python
# tft_vn_coach/logbook.py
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

- Bắt ngoại lệ cụ thể, ghi mã lỗi; `deque(maxlen=100)` gắn trong
  `logging.Handler` cho hộp đen.
- Khóa chung giữa xoay vòng log và đóng gói diag; bắt
  `PermissionError` khi rollover trên Windows, không chết luồng chính.
- AST test cấm bare `except:` và khối except chỉ
  Pass/Ellipsis/Continue/Return không log; hạ ngưỡng xuống **0**.

### 5.2 AppConfig tập trung

```python
# thứ tự nạp bất biến: defaults -> user_config.json -> CLI
@dataclass
class AppConfig:
    poll_ms: int = 200        # kiểm biên [150, 2000]
    hash_threshold: int = 6
    hex_floor: bool = False
    config_version: int = 1
```

Rút ngưỡng/poll/cooldown/ROI/màu/timeout khỏi code. Config hỏng:
sao lưu `.bad`, nạp mặc định, cờ vàng trên UI, không crash.

### 5.3 Mổ hàm UI 1.807 dòng

`overlay_v16._run_v16_pyside6` (phức tạp 262) tách tối thiểu
`OverlayState` (dữ liệu thuần, test không cần Qt), `OverlayController`,
`PanelView`, `ShopBadgeView`, `HexBoardView`. StateStore có khóa,
chỉ lưu lịch sử thô (stage, hp, gold, level, ts).

Cùng lúc: bỏ tab Log AI, drawer 6 tab còn 3, Tk chỉ hộp lỗi <80 dòng,
Rule là verdict chính, LLM F8 chỉ khi bấm hỏi. Phím giữ soi hex:
RegisterHotKey bắt nhấn xuống + QTimer 50ms kiểm `GetAsyncKeyState`
nhả phím/mất focus/timeout 10s thì ẩn. **Cấm WH_KEYBOARD_LL hook.**

**Cổng v1.6.7:** không hàm UI >120 dòng/phức tạp >15,
`except: pass == 0`, State/Config test độc lập không import PySide6,
một trận tài khoản phụ giữ phím soi hex không kẹt khi Alt-Tab.

---

## 6. v1.6.8 — Vận hành chuẩn nhà máy

### 6.1 Watchdog + circuit breaker

```python
self.last_heartbeat = time.monotonic()   # watcher, mỗi chu kỳ poll

# supervisor kiểm mỗi 2s; ocr_lock.acquire(timeout=3.0) ở mọi nơi
if not watcher_thread.is_alive():
    restart_watcher()                    # tối đa 3 lần / 5 phút
elif time.monotonic() - watcher.last_heartbeat > 5:
    trip_breaker()                       # treo: không đẻ bản sao
    log_event("WATCHER_HUNG", stack=sys._current_frames())
```

Thread chết mới restart; thread treo heartbeat thì ngắt cầu dao sang
YELLOW (F9 thủ công). Python không kill được thread treo trong
ONNX/GDI — đẻ thêm bản sao sẽ deadlock hàng loạt.

### 6.2 Fail-safe bốn trạng thái

GREEN đầy đủ · YELLOW suy giảm (mất LLM/GEP/cache lệch/cầu dao ngắt) ·
GRAY chờ (ngoài cửa sổ TFT, CPU ~0%) · RED lỗi (lệch DPI/ONNX hỏng,
ngừng suy luận). Đèn trạng thái + độ trễ ms trên pill.

### 6.3 Hộp đen diag + soak test

Một phím xuất `diag_<ts>.zip`: 100 dòng log gần nhất + config + ảnh
chụp đã che tên + RAM/threads/handles, dưới 2 giây.

**Cổng v1.6.8:** Antigravity chạy soak nén ≥2.000 chu kỳ + fault
injection (kill llama-server, ném lỗi OCR, hỏng config, cắt mạng,
đổi độ phân giải) đạt ΔThreads == 0, ΔRAM <10MB, ΔHandles ≤10,
phục hồi GREEN/YELLOW <3s, 0 crash/deadlock. Soak 6 giờ chạy trên
máy chủ dự án trước khi gắn tag: RAM tăng <15MB, CPU giao tranh
<1,5%, độ trễ đầu-cuối p95 <1,10s.

---

## 7. v1.6.9+ — Tính năng mới, làm cuối cùng

Chỉ mở sau cổng v1.6.8. Mỗi đợt tối đa một nhóm tính năng, không đội
độ trễ p95 quá +50ms, kèm test hồi quy trên log trận thật, một liếc
hiểu, tắt được, không chắc hiện `?`.

Thứ tự: Gate 0 probe GEP + phán quyết (mục 2) → board theo level + nút "vì sao" → nhịp mất máu/đồng hồ kinh
tế/chế độ khẩn cấp HP thấp → badge GIỮ HỘ/FLEX + verdict
GHÉP NGAY/CHỜ → hướng comp ở 2-1 → scout + board đối thủ (GEP) →
tổng kết sau trận 60 giây + lịch sử 10 trận. Chi tiết:
`docs/CHUC-NANG-THEO-NGUOI-DUNG.md`, cắt giảm:
`docs/CHUC-NANG-DU-THUA.md`.

---

## 8. Repo mẫu tham khảo

Chỉ đính kèm repo mẫu vào gói giao việc từ v1.6.9+; các phiên fix
không cần, tránh phân tâm và đưa code lạ vào.

| Vấn đề | Repo mẫu | Lấy gì |
|---|---|---|
| Nguồn bàn chính | Overwolf GEP chính thức | board/opponent/shop/bench event |
| Đọc bàn dự phòng | zhansan379/jcc_s18 | thanh máu, chevron sao, đồ gắn |
| Tên tướng dự phòng | jfd02/TFT-OCR-BOT | máy trạng thái mua-bán |
| Tên tướng chắc hơn | ZhongliangGuo/TFT-Copilot | ONNX phân loại từng ô sàn |
| Túi trang bị | zhansan379/jcc_s18 `item_bench.py` | lưới 9 hàng, khớp 3 đặc trưng |
| Tier lõi + matcher mờ | hexlens | MetaTFT augments_tiers, Levenshtein+Dice |
| Vẽ đè sàn/badge | JinChanChanTool, TFTSense | viền sáng mục tiêu, bong bóng ô hex |
| Panel/directive | BrickComp, smart-tft-companion, HamieXD | tab, lý do bằng số, hàng đợi đồ |
| Kỷ luật một liếc | Amberstone | một cảnh báo nổi bật, widget độc lập |
| Cache/diagnostics | hexlens, smart-tft-companion | ghi atomic, seed fallback, JSON chẩn đoán |

---

## 9. Vùng cấm sửa và SESSION_REPORT

**Vùng cấm sửa** (mọi phiên, trừ khi đề bài phiên đó ghi rõ):
cấu trúc `_run_v16_pyside6` trước v1.6.7, `SYSTEM_DECISION`, thứ tự
test cũ trong `tests/test_all.py`, dependency ngoài trong
`llm_setup.py`, luật read-only và test khóa kiến trúc.

**SESSION_REPORT** riêng ngoài zip, đủ 5 mục mỗi phiên:

1. Danh sách file sửa + số dòng diff.
2. Bảng kết quả test từ thư mục giải nén sạch.
3. Số đo thật: CPU/RAM/độ trễ, McCabe (v1.6.7), bằng chứng sai hash
   llama (v1.6.6), log GEP + đối chiếu (Gate 0).
4. Nguồn code/repo mẫu đã lấy cho từng phần.
5. Hạng mục chưa kiểm chứng được trên Windows/client TFT thật —
   ghi trung thực, không khai báo ảo.

## Siết Gate 0 sau phản biện Gemini 14/12/2026 — bắt buộc
- HARD STOP: phiên Gate 0 (v1.6.9) chỉ dựng probe `tools/gep_probe/` độc lập,
  không chạm code coach, không code DataSource trước phán quyết.
- `setRequiredFeatures()` retry mỗi 1–2s tới khi thành công;
  log `getRunningGameInfo()` để không kết luận oan khi GameID khác.
- Tiêu chí: đáng dùng khi có board + bench + items; chỉ có
  gold/hp/stage/store thì coi như chết. Kiểm apiName ghép MetaTFT,
  độ trễ <1s khi roll nhanh kèm ảnh đối chiếu, test getInfo giữa trận.
- jcc_s18 phải đo lại thanh máu/chevron/icon trên ảnh client PC UE5;
  máy trạng thái mua-bán chỉ tín hiệu phụ, không nguồn sự thật chính.
- v1.6.6–v1.6.8 chưa thêm DataSource; DataSource thiết kế ở
  v1.6.9 sau phán quyết Gate 0.

## Cập nhật thứ tự — Nguyễn chốt 14/12/2026 chiều
Gate 0 test GEP chuyển về v1.6.9 cùng giai đoạn tính năng mới.
Thứ tự mới: v1.6.6 cầm máu → v1.6.7 dọn nền/UI → v1.6.8 vận hành
→ v1.6.9 Gate 0 probe GEP + phán quyết + DataSource/jcc_s18 +
tính năng mới. Không làm probe GEP trước v1.6.9.
