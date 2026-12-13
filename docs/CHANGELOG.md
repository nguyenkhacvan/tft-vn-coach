# TFT VN AI Coach v1.6.5 (Chỉ Đọc Màn Hình · Sàn Đấu 28 Ô Hex · Tự Nhận Diện Túi Trang Bị Set 19 · Lớp Phủ 3 Lớp)

Trợ lý AI chỉ đọc màn hình cho Đấu Trường Chân Lý Việt Nam (1920×1080), kết hợp **dữ liệu thời gian thực từ MetaTFT** (đội hình meta, trang bị BiS, bảng tra cứu tiếng Việt/Anh Set 19) với bộ não cục bộ **LLM_TFT** (`llama-server` Qwen3-0.6B).

- **Chỉ đọc màn hình (Read-Only):** Không tự bấm/kéo chuột, không đọc bộ nhớ tiến trình game.
  Không có code click / input-injection / memory nào trong repo — chỉ có listener
  hotkey (F9, chỉ nghe, không gửi phím/chuột vào game).

> ⚠️ **Cảnh báo Riot:** overlay đọc màn hình vẫn có rủi ro bị Riot phạt (dù thấp hơn nhiều
> so với bot tự chơi). **Chỉ test trên tài khoản phụ, không bao giờ dùng tài khoản chính.**
> Coach chỉ gợi ý bằng chữ — không tự bấm, không tự chơi.

- **Tương thích trực tiếp TFT Việt Nam:** Đọc thẳng tên tướng tiếng Anh trong shop và so khớp lõi tiếng Việt ngay cả khi OCR mất dấu.
- **Vẫn chạy được khi chưa bật `llama-server`:** Tự động lùi về chế độ gợi ý trực tiếp từ dữ liệu MetaTFT.

## Cài đặt nhanh (Windows 10/11, Python 3.12)

Chỉ cần 3 bước — `run.bat` tự làm hết phần còn lại:

1. **Giải nén** file zip ra ổ local, ví dụ `C:\tft-vn-coach` (đường dẫn ngắn, không dấu/cách;
   **không chạy từ ổ mạng (UNC)** — `run.bat` không đổi được thư mục hiện tại từ đường UNC).
2. **Bỏ model LLM vào cùng thư mục** với `run.bat`: file `tft-qwen3-0.6b-q8_0.gguf` (610 MB).
   Tải từ fork `itslong1501/LLM_TFT`, file `gguf/tft-qwen3-0.6b-q8_0.gguf`:
   `https://media.githubusercontent.com/media/itslong1501/LLM_TFT/main/gguf/tft-qwen3-0.6b-q8_0.gguf`
   (lưu ý: link `raw.githubusercontent.com` cùng đường dẫn chỉ trả về file pointer Git LFS 134 byte,
   KHÔNG phải model — phải dùng link `media.githubusercontent.com` ở trên, hoặc `git clone` repo rồi
   `git lfs pull`). Kiểm tra sau khi tải: `SHA-256 = 3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1`
   (trên Windows: `certutil -hashfile tft-qwen3-0.6b-q8_0.gguf SHA256`).
   **Bỏ qua bước này cũng được** — không có model thì coach vẫn chạy ở chế độ gợi ý MetaTFT.
3. **Double-click `run.bat`.** Nó tự làm, theo thứ tự:
   - kiểm tra Python 3.12 (chưa có thì báo cài từ python.org, tick "Add python.exe to PATH");
   - cài thư viện nếu thiếu (lần đầu tải vài trăm MB: PySide6 + onnxruntime; mạng 4G yếu có thể mất vài phút,
     `run.bat` đã bật `--retries 10 --timeout 60` cho pip);
   - **tự setup LLM:** nếu thấy model trong thư mục thì tải `llama-server` lần đầu (~25 MB, cần mạng —
     bản Windows CPU mới nhất của llama.cpp, giải nén vào thư mục `llama\`), khởi động server trong
     cửa sổ riêng ("TFT Coach - LLM Server", log ở `llm_server.log`) rồi đợi server sẵn sàng;
     nếu chưa có model hoặc tải/khởi động lỗi thì **vẫn mở coach ở chế độ MetaTFT**, không dừng lại;
   - sync dữ liệu MetaTFT khi cần, nhắc `--calibrate` nếu chưa căn chỉnh, rồi mở overlay.

   Dấu hiệu nhận biết chế độ LLM đã bật: dòng khởi động
   `[LLM] llama-server ... đang chạy — chế độ kết hợp LLM + MetaTFT`, và overlay hiện `LLM: trực tuyến`.
   Nếu vẫn là `LLM: ngoại tuyến (dùng MetaTFT)` thì server chưa chạy — xem `llm_server.log` hoặc
   chạy tay theo mục "Chạy llama-server" bên dưới.
   **Tắt server LLM:** đóng cửa sổ "TFT Coach - LLM Server", hoặc double-click `stop_llm.bat`.
   Server chỉ nghe trên localhost (127.0.0.1:8080) — không mở ra mạng ngoài.

Chỉ dùng **Python 3.12** (không dùng 3.13+): gói `rapidocr-onnxruntime` 1.4.4 — bản mới nhất
trên PyPI tính đến 12/12/2026 — yêu cầu `Requires-Python: >=3.6,<3.13` nên pip không cài được nó trên
Python 3.13 hoặc mới hơn; bật lại 3.13+ khi chuyển sang bản rapidocr mới đã verify wheel.
Giấy phép của coach: xem file `LICENSE` (MIT).
Nếu máy chỉ có Python stub của Microsoft Store (chưa cài Python thật), lệnh
`python --version` sẽ bật cửa sổ Microsoft Store rồi mới báo lỗi — đó là hành vi của stub,
không phải lỗi của coach; cài Python thật từ python.org rồi chạy lại (run.bat tự chọn `py -3.12`
trước, kiểm tra bằng output của `--version` chứ không chỉ exit code — Store stub exit 0 dù không
có Python thật).
Nếu OCR báo lỗi thiếu `VCRUNTIME140.dll`: cài Microsoft Visual C++ Redistributable x64
— tải chính thức từ Microsoft: https://aka.ms/vc14/vc_redist.x64.exe (link rút gọn của
Microsoft, luôn trỏ tới bản v14 mới nhất được hỗ trợ; xem trang "Latest Supported Visual C++
Redistributable Downloads" trên Microsoft Learn).
(Riot client thường đã cài sẵn nên đa số máy không cần; `run.bat` cũng dừng và nhắc khi
pip báo "already satisfied" mà import vẫn lỗi).

## Sử dụng — thứ tự chạy lần đầu (làm theo đúng thứ tự)

0. **Kiểm tra màn hình:** 1920×1080, Windows Display scaling = 100% (Settings > System > Display > Scale).
   Giải nén cả thư mục build (gợi ý: `C:\tft-vn-coach` — đường dẫn ngắn, không dấu/cách;
   giữ nguyên `data/cache/` bên trong — cache có sẵn giúp chạy lần đầu offline).
   Lưu ý: cache kèm theo còn mới — ghi ngày 11/12/2026 22:28 UTC, vẫn trong TTL lookup 12 giờ
   (tới ~10:28 UTC 12/12) và TTL comps 24 giờ (tới 22:28 UTC 12/12) — nên chạy lần đầu
   offline được bằng cache có sẵn; khi hết TTL thì lần chạy có mạng tự tải mới (xem mục "Giới hạn").
   Nếu đã quá các mốc trên khi bạn cài (vd. cài sau ngày 12/12), cache kèm theo đã hết hạn —
   lần chạy đầu có mạng sẽ tự tải mới, vẫn chạy được offline bằng cache cũ nếu mất mạng.
1. **Tải và cache dữ liệu MetaTFT mới nhất:**
   ```powershell
   python main.py --sync
   ```
   (Chỉ cần làm 1 lần/ngày. Các lần chạy sau `run.bat` tự sync khi cache hết hạn — xem `--sync-if-stale`.)
2. **Chạy thử chế độ demo (không cần mở game):**
   ```powershell
   python main.py --demo
   ```
3. **Căn chỉnh tọa độ 1920×1080 lần đầu** (mở trận đấu TFT chế độ Borderless 1920×1080, **đang trong trận, shop hiện**):
   ```powershell
   python main.py --calibrate
   ```
   Kiểm tra ảnh trong thư mục `debug_crops/` và chỉnh lại tọa độ `[x, y, w, h]` trong `config_regions.json` nếu bị lệch.
   Ảnh lưu ở **tỉ lệ 1× (đúng tọa độ thật)** — đo trực tiếp trong ảnh rồi ghi vào config, không cần chia gì thêm.
   Công thức: tọa độ tuyệt đối = gốc của crop (x, y trong `config_regions.json`) + offset đo được trong ảnh crop
   (w, h giữ nguyên như đo trong crop). Ví dụ: crop `shop_1` có gốc (485, 1042), đo được vật cần đọc lệch
   (60, 10) so với góc trên-trái của crop → vùng tuyệt đối là (545, 1052, w, h).
   Lệnh này cũng in bảng đối chiếu tọa độ coach vs các nguồn tham khảo trong `regions_reference.json`
   (đặc biệt lưu ý độ lệch shop ~69px so với template hiện tại của JinChanChanTool).
   **Vùng lõi:** ảnh 3 vùng lõi luôn được lưu để đo tọa độ, nhưng để kiểm tra *chữ* lõi thì phải chạy
   lại `--calibrate` trong một vòng chọn lõi (2-1/3-2/4-2, ~30 giây) — ngoài vòng lõi, màn hình không hiện lõi.
   Nếu chạy `--calibrate` ở sảnh/màn hình chờ, coach sẽ cảnh báo "có vẻ chưa vào trận" — đừng căn chỉnh theo ảnh đó.
4. **Chạy Overlay trong trận** (khởi chạy `llama-server` ở `127.0.0.1:8080` nếu muốn dùng chế độ kết hợp LLM — xem mục dưới):
   ```powershell
   python main.py
   ```
   Hoặc double-click **`run.bat`** (tự cài thư viện nếu thiếu, tự setup + khởi động LLM nếu có model,
   sync khi cần, nhắc `--calibrate` nếu chưa căn chỉnh rồi mới mở overlay).
   Nhấn phím **`F9`** trong trận để cập nhật gợi ý ngay; **`F8`** hỏi LLM cục bộ (cả vòng thường lẫn chọn lõi);
   **`F7`** đổi nhanh Top 3 đội hình; **`F6`** ẩn/hiện toàn bộ lớp phủ.
   Overlay mặc định **xuyên chuột** (không chặn click game); nhấn **`F5`** để mở khóa
   kéo di chuyển / bấm chọn tab (Bàn cờ, Đồ, Odds, Lõi, Scout, **`Log AI`**), nhấn **`F5`** lần nữa để khóa lại xuyên chuột.
   Ở vòng chọn lõi (2-1/3-2/4-2), F9 hiện gợi ý **chọn lõi** thay cho gợi ý vòng
   (đủ 3/3 lõi đọc được + nhận diện được; bấm lại F9 trong cùng vòng thì về gợi ý vòng thường).
   Nếu chỉ đọc/nhận diện được 2/3 lõi, F9 vẫn hiện gợi ý chọn trong 2 lõi đã biết, kèm nhãn
   "Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình" (ô chưa rõ
   không bao giờ được chọn); dưới 2/3 thì F9 chỉ hiện gợi ý vòng chung, không đoán tên lõi.
   Game phải chạy ở chế độ **Borderless 1920×1080, KHÔNG phải Exclusive Fullscreen**
   (fullscreen độc quyền lấn mọi overlay, không overlay nào hiện được — xem mục hotkey bên dưới).
   **Thoát overlay:** bấm **`Shift+F5`** từ bất kỳ đâu (kể cả khi đang xuyên chuột),
   hoặc bấm **`F5`** để mở khóa rồi bấm nút đỏ **`✕`** trên thanh tiêu đề / **`✕ Tắt TFT VN AI Coach`**,
   hoặc chuột phải biểu tượng **TFT VN AI Coach** ở khay hệ thống (System Tray) → *Tắt*,
   hoặc đóng cửa sổ console đen phía sau / Alt+Tab + `Ctrl+Q`. Ngoài ra mặc định Coach sẽ
   **tự đóng sạch khi game TFT tắt hẳn** (dùng `--no-auto-exit` nếu muốn giữ Coach mở sau khi thoát game).
   Model OCR đi kèm gói pip `rapidocr-onnxruntime` 1.4.4 (3 file .onnx det/rec/cls ~16 MB
   nằm trong gói, không tải thêm từ mạng lúc chạy) — lần mở đầu chỉ khởi động engine tại chỗ
   (vài giây, có dòng "[OCR] Đang khởi động OCR lần đầu..."), không phải ở F9 đầu tiên trong trận.

## Kiểm tra F9 trên PC thật

Chưa verify được trong sandbox — phải làm 1 lần trên PC Windows thật trước khi coi hotkey là xong.
Game chạy **Borderless 1920×1080**, coach mở bằng `run.bat`. Cách biết đang chạy đường nào:
dòng console `[overlay] PySide6 thất bại (…) — dùng Tkinter fallback.` chỉ xuất hiện ở đường Tk;
không có dòng đó nghĩa là đang chạy PySide6.

- **Đường PySide6:** focus cửa sổ game, bấm **F9** → overlay cập nhật gợi ý mới. Chơi tiếp
  5+ phút rồi bấm F9 lần nữa → overlay vẫn phải cập nhật. **Pass = gợi ý làm mới cả 2 lần.**
- **Đường Tk (ép fallback):** tắt coach, đổi tên tạm thư mục `PySide6` trong
  `Lib\site-packages` của đúng Python mà `run.bat` chọn (tìm bằng
  `py -3.12 -c "import sysconfig; print(sysconfig.get_paths()['purelib'])"` — `run.bat`
  thử `py -3.12` trước nên thường là Python 3.12 đó; nếu máy chỉ có 3.13 thì thay bằng
  `py -3.13 ...`; vd đổi thành `PySide6.bak`) để import PySide6 thất bại, rồi mở coach
  **trực tiếp bằng `py -3.12 main.py` (hoặc `py -3.13 main.py` nếu đó là bản vừa tìm) —
  KHÔNG dùng `run.bat` cho lần kiểm tra này** (gate import ở đầu `run.bat` sẽ fail khi
  PySide6 bị đổi tên, pip thì vẫn coi PySide6 là đã cài (dist-info còn nguyên) nên không
  cài lại, kiểm tra sau pip exit 1 và coach không bao giờ mở; chạy `main.py` trực tiếp thì
  bypass gate — `main.py` chỉ import stdlib ở top-level, PySide6 chỉ được import lười bên
  trong `_run_pyside6_overlay` nên fallback sang Tk hoạt động). Console phải in dòng
  `[overlay] PySide6 thất bại … dùng Tkinter fallback.`, rồi làm lại đúng bài kiểm tra F9
  như trên (focus game, bấm F9 → overlay cập nhật; lặp lại sau 5+ phút chơi). Sau đó
  **đóng overlay** — bước này chỉ xác nhận tiến trình thoát sạch (không còn process coach
  chạy ngầm); việc unregister hotkey khi đóng được kiểm bằng guard trong tiến trình
  (test [93]) cộng với bước mở lại dưới đây, vì đóng overlay là tắt luôn process nên
  "bấm F9 sau khi đóng" không chứng minh được gì thêm (Windows tự giải phóng hotkey của
  process đã chết). Cuối cùng **đổi lại tên thư mục thành `PySide6`**, mở lại coach
  và xác nhận F9 đăng ký lại được (overlay cập nhật khi bấm F9, không còn dòng fallback).

**FAIL =** bấm F9 sau khi focus game mà overlay không cập nhật, hoặc overlay không bao giờ cập nhật,
hoặc sau khi đóng overlay mà process coach vẫn còn chạy (kiểm tra bằng `tasklist | findstr python.exe`
trong Command Prompt — không còn dòng `python.exe` của coach là pass).

## Chạy llama-server tay (không cần nữa nếu dùng run.bat — chế độ kết hợp LLM)

Từ v1.3.2, `run.bat` đã tự làm hết mục này: chỉ cần bỏ model vào cùng thư mục rồi chạy `run.bat`.
Các bước dưới đây chỉ dành cho ai muốn chạy server bằng tay (vd. để debug, hoặc chạy server
trên máy khác). Chế độ LLM dùng model LLM_TFT (Qwen3-0.6B) chạy local qua `llama-server`. Không bật
thì coach vẫn chạy bình thường bằng gợi ý MetaTFT. Muốn bật bằng tay:

1. **Model:** file `tft-qwen3-0.6b-q8_0.gguf` (639.447.008 byte ≈ 610 MB) — tải từ repo fork
   `itslong1501/LLM_TFT` (repo gốc `34306/LLM_TFT` đã 404), file `gguf/tft-qwen3-0.6b-q8_0.gguf`:
   `https://media.githubusercontent.com/media/itslong1501/LLM_TFT/main/gguf/tft-qwen3-0.6b-q8_0.gguf`
   (lưu ý: link `raw.githubusercontent.com` cùng đường dẫn chỉ trả về file pointer Git LFS 134 byte,
   KHÔNG phải model — phải dùng link `media.githubusercontent.com` ở trên, hoặc `git clone` repo rồi
   `git lfs pull`). Kiểm tra sau khi tải: `SHA-256 = 3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1`
   (khớp với SHA trong README của repo; trên Windows: `certutil -hashfile tft-qwen3-0.6b-q8_0.gguf SHA256`).
   Model KHÔNG có trong file zip của coach — phải tải riêng theo link trên rồi chép sang PC,
   tốt nhất là **cùng thư mục với `run.bat`** (để `run.bat` tự tìm thấy; thư mục con `models\` cũng được).
   Chạy tay thì để ở bất cứ thư mục nào, nhớ đường dẫn để dùng ở bước 3.
2. **llama-server:** tải bản Windows CPU của llama.cpp từ GitHub Releases của
   `ggml-org/llama.cpp` (file zip `llama-*-bin-win-cpu-x64.zip`), giải nén vào một thư mục.
3. **Chạy server** (mở terminal trong thư mục vừa giải nén — **PowerShell** mặc định trên Windows 11):
   ```powershell
   .\llama-server.exe -m <đường-dẫn-tới-file-model>\tft-qwen3-0.6b-q8_0.gguf --host 127.0.0.1 --port 8080 --ctx-size 4096
   ```
   Thay `<đường-dẫn-tới-file-model>` bằng thư mục đã chép model ở bước 1 (vd. `C:\tft-vn-coach\models`
   nếu giải nén coach ra `C:\tft-vn-coach` như gợi ý ở bước 0; nếu giải nén chỗ khác thì dùng đường
   dẫn thật của máy bạn — đường dẫn mẫu trong lệnh trên KHÔNG tự đúng). Dùng `cmd.exe` thì bỏ `.\`
   và `.exe`: `llama-server -m <đường-dẫn-tới-file-model>\tft-qwen3-0.6b-q8_0.gguf --host 127.0.0.1 --port 8080 --ctx-size 4096`.
   (PowerShell không tìm lệnh trong thư mục hiện tại nên `llama-server` trần sẽ báo "not recognized" —
   phải có `.\` và `.exe`.)
   Đợi dòng chứa `listening on http://127.0.0.1:8080` rồi mới mở coach — bản llama.cpp cũ in
   `main: server is listening on http://127.0.0.1:8080`, bản hiện tại in
   `srv  llama_server: listening on http://127.0.0.1:8080` (có tiền tố timestamp, tag khác);
   cả hai đều tính là server đã nghe. Kiểm tra chắc chắn nhất là mở
   http://127.0.0.1:8080/health (coach cũng tự probe endpoint này lúc khởi động).
   Server chỉ nghe trên localhost (127.0.0.1) — không mở ra mạng ngoài; coach cũng chỉ nối
   localhost, trừ khi chạy với `--allow-remote-server` (chỉ dùng khi tự chạy llama-server
   trên máy khác trong mạng nhà).
4. **Mở coach:** dòng khởi động phải là `[LLM] llama-server ... đang chạy — chế độ kết hợp LLM + MetaTFT`,
   và overlay hiện `LLM: trực tuyến`. Nếu vẫn là `LLM: ngoại tuyến (dùng MetaTFT)` thì server chưa chạy
   hoặc sai cổng — kiểm tra lại bước 3.
5. **A-B test (đối chiếu verbatim vs reword, chỉ để kiểm chứng, không bắt buộc):**
   ```powershell
   python -m tft_vn_coach.ab_test --limit 10 --out ab-report.json
   ```
   Chạy đủ 60 states thì bỏ `--limit`. Mỗi state gọi LLM 2 lần nên toàn bộ ~120 lần gọi, mất vài phút đến ~30 phút tùy CPU (mỗi lần gọi có thể tới 15 s trên CPU yếu); dùng `--limit 10` để thử nhanh.
   Tiến độ in ra từng state, báo cáo ghi dần sau mỗi variant nên Ctrl+C giữa chừng vẫn giữ
   được variant đã xong.

## Thay đổi ở v1.4.2 — sửa P0 cho `--capture` theo phản biện Gemini (12/12/2026)

- **Không còn kẹt khi OCR mù:** cổng chính là cửa sổ game ở phía trước
  (tiêu đề "League of Legends", chỉ đọc qua Win32). Game đang foreground mà
  OCR không đọc được vòng/vàng liên tục 100 giây thì coach chụp ảnh chẩn
  đoán `ocr_blind_diagnostic` (tối đa 10) kèm OCR thô để soi lỗi tọa độ.
  Bấm **F8** bất cứ lúc nào để chụp tay ngay 1 lượt (chỉ nghe phím như
  F9/F10, không gửi input vào game).
- **Ít tải máy hơn:** poll 3 tầng — game không foreground thì không chụp/
  không OCR; mỗi 1,5 giây chỉ hash rẻ 3 dải shop/vòng/vàng, không đổi thì
  bỏ qua OCR + template. Tiến trình tự hạ ưu tiên BELOW_NORMAL trên Windows.
- **Trigger cân bằng hơn:** định kỳ 90 giây; `shop_changed` giữ dự trữ
  (tối đa 15 lượt trước phút 15 hoặc cấp 7, còn lại để cuối trận); thêm
  trigger shop nửa sáng nửa xám (`mixed_lit_gray`); vòng lõi chụp ở
  +0,5s/+2,5s và thêm khi vùng lõi đổi mạnh (reroll, tối đa 4/vòng lõi);
  đổi vòng chụp trễ 1,2 giây tránh mờ chuyển cảnh.
- **Dữ liệu đo trung thực hơn:** ảnh toàn màn JPEG 95 không subsampling
  (4:4:4) + 3 dải PNG lossless biên rộng (dưới/trên/trái) bên cạnh ảnh cắt
  vùng đo; metadata thêm box/confidence OCR, thời gian grab/OCR/template,
  dHash 3 dải + độ lệch, rect cửa sổ/client game, vị trí chuột;
  `index.json` có p50/p95 thời gian và được ghi lại sau mỗi lượt chụp
  (tắt đột ngột vẫn còn thư mục dùng được). Zip lưu ảnh dạng stored,
  JSON/txt dạng deflated.
- **An toàn Windows:** bật DPI awareness Per-Monitor V2 trước khi chụp,
  chọn màn hình chứa cửa sổ game khi nhiều màn hình, phát hiện màn hình
  đen (Fullscreen) và cảnh báo chuyển Borderless thay vì lưu ảnh đen.
  Lúc khởi động in checklist riêng tư + cảnh báo **Ctrl+C để dừng, đừng
  bấm nút X**.
- **Che đen tự động mặc định BẬT:** cột tên bảng điểm + góc dưới-phải bị
  che trong ảnh toàn màn/dải rộng (giữ cột máu, chat góc dưới-trái và
  bàn/ghế); ảnh cắt vùng đo không bị che. Tắt bằng `--no-redact` nếu cần
  dữ liệu gốc. Vẫn chỉ chụp bằng **tài khoản phụ**, tắt hiển thị tên người
  chơi trong cài đặt TFT nếu được, tránh gõ chat lúc chụp.

## Thay đổi ở v1.4.1 — chụp tự động `--capture` (12/12/2026)

Không cần chụp tay từng cảnh nữa. Chạy một lệnh, chơi trọn 1 trận bằng
**tài khoản phụ**, xong bấm **Ctrl+C** là có 1 file zip gửi đi:

```powershell
python main.py --capture
```

- Coach tự poll màn hình ~1,5 giây/lượt (chỉ đọc, không bấm phím/chuột,
  không cần overlay/LLM; template shop có thì dùng, không có vẫn chụp OCR-only).
  Chưa vào trận thì in trạng thái chờ, không lưu ảnh rác.
- Tự chụp khi: đổi vòng, vòng lõi 2-1/3-2/4-2 (tối đa 3 ảnh/vòng lõi),
  vàng thấp/ô xám/không đủ tiền mua (chỉ lúc mới bước vào trạng thái đó),
  shop có Akali, có ô trống, shop thay đổi, và định kỳ 60 giây. Giới hạn
  120 lượt chụp / 50 phút rồi tự dừng đóng gói; Ctrl+C lúc nào cũng đóng gói
  phần đã chụp, không mất dữ liệu.
- Mỗi lượt chụp lưu: ảnh toàn màn hình JPEG 92, ảnh cắt lossless các vùng
  shop/HUD/vòng/lõi/cột Tộc/Hệ/ghế chờ/khay đồ, và metadata JSON (trigger,
  vòng/vàng/cấp/máu, OCR thô + đã parse, từng ô shop kèm điểm template/
  ô xám/biến thể Akali). Kèm `index.json`, `system_info.json` (OS/Python/
  cv2/rapidocr/độ phân giải/DPI/cấu hình vùng đọc/manifest template) và
  `README.txt` trong thư mục `capture-YYYYMMDD-HHMMSS/`, đóng thành
  `tft-coach-capture-YYYYMMDD-HHMM.zip` ở thư mục coach.
- **Cảnh báo riêng tư:** ảnh toàn màn hình hiện tên tài khoản/chat và mọi thứ
  trên màn hình. Mở xem trước khi gửi, chỉ gửi cho người tin tưởng.
- Tọa độ cột Tộc/Hệ/ghế chờ/khay đồ trong ảnh cắt là **ước lượng rộng** để
  đo lại từ chính dữ liệu này; vùng shop/HUD/lõi lấy theo `config_regions.json`
  nếu đã calibrate.

## Thay đổi ở v1.4.0 (so với v1.3.2) — đối chiếu template shop + xuyên chuột (12/12/2026)

Cơ chế lọc từ phân tích TFT Auto S18 (chỉ lấy ý tưởng, code viết lại clean-room;
phản biện Gemini "Neon High" đã loại bỏ đọc ghế chờ bằng icon vì ghế chờ là mô hình 3D):

- **Đối chiếu chéo shop bằng template (`tft_vn_coach/templates.py`):** sync tải splash
  Set 19 từ Data Dragon, tiền xử lý thành 1 file `data/templates/shop_templates.npz`
  (~0,4 MB, 94 tướng) + `manifest.json`; runtime chỉ đọc .npz. Khớp NCC trên **vùng sạch**
  của thẻ shop (phần trên/phải, tránh chữ tộc/hệ ở trái-dưới và thanh tên ở đáy thẻ),
  độ tin cậy 3 vùng (high / ambiguous / unrecognized, ngưỡng tạm chờ golden screenshots).
  Template **không bao giờ đè tên OCR** — lệch thì ghi log; việc duy nhất template quyết
  là **phân biệt 2 biến thể Akali** (OCR đọc cả hai là "Akali"). Ô trống/đã mua phát hiện
  bằng độ sáng trung bình + độ lệch chuẩn trước khi khớp. Không có template (offline lần
  đầu/cache hỏng) thì coach chạy đúng như v1.3.2 (chỉ OCR). OpenCV được dùng khi có sẵn
  (`rapidocr-onnxruntime==1.4.4` vốn đã kéo `opencv-python` theo), không thì numpy thuần
  cho cùng điểm số; không thêm dependency mới.
- **Ô xám là tín hiệu phụ:** kiểm tra không đủ vàng chính vẫn là phép tính chính xác
  vàng OCR < giá tướng; độ bão hoà màu ô shop (P80 saturation pixel sáng, tỉ lệ so với
  artwork gốc của tướng khớp template) chỉ đối chiếu và ghi cảnh báo khi hai tín hiệu lệch nhau.
- **Overlay xuyên chuột + F10:** mặc định không chặn click game; F10 bật chế độ kéo
  di chuyển, F10 lần nữa khóa lại. Đường Tk dùng `WS_EX_TRANSPARENT` tương đương trên
  Windows; không áp được thì giữ tương tác (nút bấm vẫn dùng được).
- **Telemetry quỹ đạo vàng:** ghi (vòng, vàng, cấp, máu, thời gian) mỗi F9, chỉ để
  log/đối chiếu — **chưa dùng cho gợi ý hay suy luận bàn/ghế**.
- **Chưa hiệu chỉnh:** tọa độ vùng artwork shop (`shop_art_1..5`) là ước lượng suy từ
  vùng tên shop; phải `--calibrate` + chụp golden screenshots trên PC thật mới tin được
  số template/xám. Ghế chờ vẫn **chưa đọc được** (mô hình 3D).

## Thay đổi ở v1.3.2 (so với v1.3.1) — auto-setup LLM qua run.bat (12/12/2026)

- **`run.bat` tự setup LLM:** giải nén zip → bỏ file model `tft-qwen3-0.6b-q8_0.gguf` vào cùng thư mục
  → chạy `run.bat` là xong. `setup_llm.py` (mới, chỉ dùng stdlib) + module `tft_vn_coach/llm_setup.py`
  tự làm: thấy model thì tải `llama-server` lần đầu (~25 MB, bản Windows CPU mới nhất của llama.cpp —
  lấy qua GitHub API danh sách release, KHÔNG dùng `/releases/latest` vì endpoint đó hiện trỏ tới bản
  v1.1.1 không có file binary; đã verify live: release b13171, asset `llama-b13171-bin-win-cpu-x64.zip`,
  25.741.203 byte), giải nén vào thư mục `llama\`, khởi động server trong cửa sổ riêng (log `llm_server.log`),
  đợi `/health` tối đa 90 giây rồi mới mở coach. Không có model / tải lỗi / khởi động lỗi → **vẫn mở coach
  ở chế độ MetaTFT**, không dừng lại (setup_llm luôn trả 0).
- **Chống file model giả:** `validate_model` chặn file <100 MB (bẫy phổ biến nhất: link `raw.githubusercontent.com`
  chỉ trả file pointer Git LFS 134 byte) và kiểm tra SHA-256 khớp `3fdf0cc1…` trước khi khởi động server.
- **`stop_llm.bat` (mới):** tắt server LLM bằng `taskkill /F /IM llama-server.exe`.
- **Hint `[LLM]` lúc khởi động (`main.py`)** nay chỉ về `run.bat` trước, còn lệnh chạy tay vẫn nằm trong README.
- Test: [116]–[126] (find_model/find_llama_server, validate_model, pick_cpu_asset, build_server_command,
  /health probe, download_and_extract qua file://, start_server, setup_llm no-model + server-đã-chạy) —
  **tổng 126 checks**, demo exit 0.

## Sửa sau review độc lập (fix round v1.3 — 10 P1 + 13 P2, 11/12/2026)

Review độc lập (0 P0, 10 P1, 13 P2 — `review-3checks-v1.3.md`) kết luận "NEEDS FIXES FIRST";
đã sửa hết 23 mục, test lên 24 checks:

- **P1-1 dHash:** hash keyframe cũ 8×8 quá thô (16 tên shop chỉ ra 5 hash khác nhau, mọi crop
  đồng màu đều hash 0) → nay hash 16×16 trên crop đã OTSU-binarise + upscale 3×, kèm checksum
  pixel (tổng + tổng bình phương) để crop đồng màu khác nhau không collide; có regression test
  với đúng 2 tập tên của review (Ahri/Mel vs Ashe/Annie/Aatrox/Akali/Galio).
- **P1-2:** một ô OCR lỗi không còn giết cả capture — từng slot shop, từng số HUD, từng lõi
  đều try/except riêng, ô lỗi trả "" và ghi vào raw_log.
- **P1-3/P1-4:** `advise_round`/`validate_and_enhance_plan`/`render_plan_prompt` chuẩn hoá state
  ngay từ đầu (`.get` + mặc định, bỏ entry không có `name`, `gold=None` không còn `TypeError`).
- **P1-5:** `advise_augment` đã nối vào `on_refresh` (qua `advice_for_snapshot` trong `main.py`):
  vòng lõi hiện gợi ý chọn lõi thay cho gợi ý vòng; có test wiring bằng snapshot giả.
- **P1-6:** lần đầu chạy không mạng + không cache in thông báo rõ ràng và thoát mã 1 (không còn
  traceback trần); có cache thì chạy offline; `run.bat` dừng sau `--sync` lỗi.
- **P1-7:** không còn gọi mạng khi đang chơi — `advise_round` chỉ đọc `comp_details` từ cache;
  `comp_details` của 15 đội top được tải trước ở `--sync`/startup (ở v1.3 là 10; từ v1.3.1 là 15).
- **P1-8:** giữ reference cho Win32 hotkey filter (`app._vn_hotkey_filter`) để CPython không
  garbage-collect nó sau khi hàm đăng ký trả về. **Cần 1 lần chạy trên Windows để xác nhận F9
  vẫn hoạt động sau vài phút chơi** — xem mục "Kiểm tra F9 trên PC thật" (không verify được trong sandbox).
- **P1-9:** Tk fallback đã bind F9 (`root.bind("<F9>", ...)`) — nhưng đây là binding theo cửa sổ,
  chỉ kích hoạt khi cửa sổ overlay đang focus; nút bấm vẫn là đường click. (Ở v1.3 là vậy;
  từ v1.3.1 Tk dùng `RegisterHotKey` toàn cục trong thread riêng, binding cửa sổ chỉ còn là
  dự phòng cuối khi Win32 đăng ký thất bại — xem Q9 ở mục v1.3.1.)
- **P1-10:** bỏ `Qt.Tool` khỏi flag cửa sổ PySide6 (Windows re-parent cửa sổ Tool nên overlay
  có thể biến mất sau game), chỉ giữ `WindowStaysOnTopHint`; README ghi rõ phải dùng Borderless.
- **P2-1:** rect TFT-OCR-BOT đã có nguồn: `jfd02/TFT-OCR-BOT screen_coords.py @ c3c8a7e…`
  (SHOP_POS origin + CHAMP_NAME_POS offsets, GOLD_POS, AUGMENT_POS, ROUND_POS); đã sửa w shop
  120 → 117/116/115/104/104 (file nguồn dùng dạng góc `(x,y,x2,y2)`, w = x2−x1).
- **P2-2:** rect augment ndh0408 về `null` — chỉ y=0.4 (=432) có nguồn, x/w/h cũ là ước lượng.
- **P2-3:** `config_regions.json` hỏng (JSON sai / top-level không phải object) không còn crash
  startup: cảnh báo, sao lưu thành `config_regions.json.bad`, dùng mặc định.
- **P2-4:** carry không hợp lệ sau in/out nay bị xoá về `""` (warning vẫn giữ).
- **P2-5:** cap roll 3/vòng đếm số lần **gợi ý** roll (xấp xỉ — coach không quan sát được roll thật;
  xem ghi chú trong code `_apply_roll_cap`).
- **P2-6:** `run.bat` gate cài thư viện bằng import check (`mss, PySide6, rapidocr_onnxruntime`)
  thay vì `data\cache\` tồn tại; thêm kiểm tra Python 3.12–3.13; dừng sau `--sync` lỗi.
- **P2-7:** `--calibrate` in ứng viên rect cần thử cạnh mỗi lệch + cảnh báo nếu màn hình không
  1920×1080; nhắc xác nhận Windows scaling = 100% (coach không tự đo được scaling).
- **P2-8:** patch đổi thì refetch cả `lookup_vi` (và index lại trước comps), không chỉ comps/meta.
- **P2-9:** fallback mua tướng nhưng bàn đầy không field được thì kèm note "mua để chờ lên 2★,
  chưa vào sân (bàn đã đầy)".
- **P2-10:** `run_overlay` fallback sang Tk với mọi lỗi PySide6, không chỉ `ImportError`.
- **P2-11:** overlay hiện 1 dòng trạng thái OCR (dòng raw_log đầu tiên, hoặc "Shop đọc được n/5 ô").
- **P2-12:** validation Data Dragon/tftkit là kiểm tra offline lúc phát hành, không có footprint
  runtime; không có endpoint player nên không có cache "player 15 min" nào cả.
- **P2-13:** lõi được đọc ở mọi vòng lõi (2-1/3-2/4-2) bất kể shop có rỗng hay không.

**Re-review vòng 2 (`review-3checks-v1.3-round2.md`): 3/3 check PASS, 0 P0/P1 còn lại — READY TO PACKAGE.**
4 phát hiện nhỏ còn lại đã sửa luôn: **N1** prefetch `comp_details` chạy song song (5 worker,
timeout 5s/request, có dòng tiến trình) thay vì tuần tự 10×15s — mạng treo không còn kẹt
startup tới ~150s; **N2** sửa 2 số dòng trích dẫn TFT-OCR-BOT sai trong `regions_reference.json`
(stage: line 50 → 35; shop slots: lines 54,56–60 → 54,57–61); **N3** xoá hàm chết
`cache_files_exist()` trong `main.py`; **N4** `run.bat` kiểm tra đủ 7 thư viện
(`requests, mss, PIL, numpy, rapidocr_onnxruntime, PySide6, keyboard`).

## Thay đổi ở v1.3.1 (so với v1.3) — fix round theo review của Gemini (12/12/2026)

Gemini đối chiếu v1.3 và **không pass 5 điểm** (Q1, Q4+Q15-P1a, Q6+Q15-P1b, Q7, Q8) + 3 điểm
cần verify (Q5 dHash, Q9 Tk hotkey, Q10 roll cap) + 2 điểm research (Q11, Q12) + 2 điểm
hướng đi (Q13, Q14) + 3 rủi ro Q15. Đã sửa hết (test lúc đó là 52 checks: 24 cũ + 14 fix round + 14 review round; số hiện tại xem `tests/test_all.py`):

- **Q1 — SYSTEM_DECISION khôi phục verbatim (chuỗi đã train):** `Bạn là huấn luyện viên TFT Set 19 cấp Thách Đấu, điều khiển tool tự chơi. Đọc trạng thái và chỉ trả lời đúng một object JSON theo yêu cầu.` Bản reword ở v1.2/v1.3 chưa từng được test với trọng số đã train, và README LLM_TFT cảnh báo model chỉ trả lời tốt đúng format đã train. Chuỗi gốc nói "điều khiển tool tự chơi" nhưng coach là **100% read-only** — không có code click / input-injection / memory nào trong repo (chỉ có listener hotkey, không gửi phím/chuột vào game), nên wording không thể làm coach hành động, nó chỉ khớp format model đã học. Kèm **A-B harness** (`tft_vn_coach/ab_test.py` + 60 seed states trong `ab_seed_states.json`): so verbatim vs reword trên model thật theo tỉ lệ JSON hợp lệ, tỉ lệ fallback, số warning, và độ đồng thuận action/carry/buy/items. Chạy trên PC: `python -m tft_vn_coach.ab_test` (cần llama-server chạy).
- **Q4 — Validator mô phỏng từng bước (stepwise simulation):** plan được chạy theo đúng thứ tự sell → buy → out → in → items → front → action, mỗi bước đọc state ĐÃ cập nhật (vàng sau bán/mua, bench sau bán/mua/ra sân, bàn sau ra/vào sân). **Ngân sách vàng cộng dồn:** tổng chi (mua + level 4v / roll 2v) so với vàng + tiền bán (bán 1★ = cost, 2★ = 3×cost−1, 3★ = 9×cost−1); plan vượt ngân sách bị hạ cấp từng bước, không lặng lẽ chấp nhận. **Tràn bench:** mua chỉ được khi hàng chờ còn chỗ (9 ô), trừ khi mua để ghép (3 bản giống nhau tự gộp 1★→2★/2★→3★, đồ trên các bản gộp được giữ lại). **Xung đột:** cùng tướng vừa bán vừa vào sân → ưu tiên vào sân, bỏ khỏi bán; `in` phải ở hàng chờ hoặc vừa mua trong cùng plan.
- **Q6 — Ghi cache nguyên tử (atomic):** mọi file cache ghi bằng temp file → flush → fsync → `os.replace`, kèm lock theo từng key — 5 worker prefetch song song không còn làm rách file. **Prefetch:** timeout 5s → **8s** (đỡ rớt trên mạng 4G yếu), danh sách ưu tiên top **15** đội meta thay vì top 10 cố định.
- **Q7 — Indexing robust:** luật "ưu tiên `DA_*`, bỏ `TFT19_*`" hạ xuống heuristic có log warning (mọi dòng legacy bị bỏ, dòng chỉ có legacy, cost lạ, tướng không trait đều ghi vào `index_warnings`, in ra khi sync). **Kiểm tra số lượng sau sync:** `validate_index_counts()` báo ngay nếu units/traits/items/augments/comps thấp bất thường (ngưỡng rất lỏng so với số thật Set 19). **Akali:** tách "possible traits" (union `[Freestyle, K/DA, True Damage]`, giữ để tra cứu) khỏi "contributing traits" — mỗi biến thể lưu riêng (`unit_en_to_variants`: `[K/DA]` và `[Freestyle, True Damage]`); đếm tộc chỉ cộng ĐÚNG 1 biến thể (biến thể khớp tộc của đội đang chơi, không thì biến thể đầu tiên).
- **Q8 — Lõi 2/3:** 3/3 nhận diện được → gợi ý đầy đủ như cũ. **2/3 → vẫn gợi ý chọn trong 2 lõi đã biết** (không bao giờ chọn ô chưa rõ), kèm nhãn rõ ràng: "Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình". Dưới 2/3 → chỉ gợi ý vòng chung, không đoán tên lõi. Vision giữ đúng vị trí từng ô (kể cả ô chưa nhận diện) để chỉ số pick không lệch.
- **Q5 — dHash cứng hơn:** ngưỡng Hamming nghiêm ngặt (≤4 bit trên 256 bit + checksum pixel khớp chính xác mới coi là cùng shop); debounce — hash mới phải lặp lại 2 lần chụp liên tiếp mới thành baseline (baseline đầu tiên set ngay); **vòng/vàng/cấp đổi thì OCR lại toàn bộ shop dù dHash gần như không đổi.** Không thêm checksum thứ hai (theo Gemini: không sửa được vấn đề tương tự cảm quan).
- **Q9 — Tk fallback hotkey toàn cục:** thay binding theo cửa sổ bằng Win32 `RegisterHotKey` chạy trong thread riêng, đẩy sự kiện vào mainloop Tk qua `event_generate("<<VNRefresh>>")`; UnregisterHotKey khi đóng cửa sổ, giữ reference chống GC. Hỏng/không phải Windows → fallback về binding cửa sổ cũ.
- **Q10 — Roll cap (chỉ log):** thêm tín hiệu đối chiếu phụ — sau gợi ý roll, lần gọi sau thấy vàng đúng -2g VÀ shop đổi thì ghi chú "có thể bạn đã roll thật". Chỉ để đối chiếu, **không thay cap đếm số lần gợi ý**.
- **Q12 — CommunityDragon Set 19 (đã verify live 12/12/2026, xem `q12-cdragon-verdict.md`):** kết luận là **CHƯA CHỨNG MINH ĐƯỢC** — Team Planner chắc chắn KHÔNG có Set 19 (chỉ tới TFTSet18); file TFT chính `cdragon/tft/en_us.json` (23,1 MB) có tồn tại nhưng không đọc được nội dung qua text fetch nên chưa kết luận được bên trong có Set 19 hay không. Giữ nguyên vị trí Data Dragon: **Riot Data Dragon 16.24.1 đã verify live có Set 19** (`DA_19_Ahri`, 2 Akali 5-cost, 4 tướng 7-cost). Hệ quả: #3 TFT_DDragon trong bảng 20 repo cần sửa — README của nó liệt kê patch tới 18.7 (17/11/2026), chưa có 19.x, nên trích Data Dragon 16.24.1 thay vì nó cho tới khi kiểm lại file data của nó; #15 tftkit giữ nguyên (builder CDragon chỉ dùng cho Set 18, Set 19 dùng DDragon+LoLChess).
- **Q11 — 3 repo Gemini nêu thêm (đã verify, xem `q11-repos-verification.md`):** MoritzH42/TFT-Overlay và j-h-a-n/tft-overlay **không xác minh được** (GitHub API 403, tìm web 0 kết quả) — loại, không đưa vào bảng. RiotGames/developer-relations **có thật** (857★) nhưng chỉ là repo báo bug + sample RSO (OAuth), không có nội dung TFT/overlay/screen reading — không mượn được gì cho coach.
- **Q13 — Hướng v1.4 (chỉ ghi roadmap, không làm):** nền nhẹ là shop-diff + theo dõi event/vòng; template matching có điều kiện trên các ô bench/item vừa đổi; ONNX/YOLO chỉ khi CPU cho phép. Không thêm model vision mới ở v1.3.1.
- **Q14 — Checklist phát hành:** trước khi đóng gói bản mới, chạy `python build_set.py --set 19` của tftkit để validate dữ liệu (không chạy lúc user dùng). TFT_DDragon vẫn chỉ là tham khảo (không license — không bao giờ copy dữ liệu của nó).
- **Q15 — Cứng hoá rủi ro:** kiểm tra sanity OCR trước khi dùng số liệu (vàng >300, cấp ngoài 1–11, vòng sai định dạng, tên shop lạ đều cảnh báo/bỏ); health check LLM lúc startup (in rõ chế độ kết hợp hay fallback); timeout gọi LLM 30s → 15s; overlay hiện dòng trạng thái LLM (trực tuyến / ngoại tuyến); `run.bat` giữ gate đủ 7 thư viện và ghi lỗi vào `coach_error.log` kèm timestamp thay vì nuốt lặng.

### Sửa thêm sau 3 vòng tự kiểm v1.3.1 (review round, 12/12/2026 — code, PC, safety)

Cả 3 vòng tự kiểm đều chạy xong. Vòng safety **PASS** (0 P0, 2 P1, 6 P2 — đã sửa hết).
Vòng PC **FAIL** (1 P0, 7 P1, 13 P2 — đã sửa hết, xem dưới). Vòng code **FAIL**
(2 P0, 5 P1, 10 P2 — đã sửa hết, xem dưới). Sau các vòng sửa, test lúc đó là **52 checks** (24 cũ + 28 mới),
tất cả pass, demo exit 0 — số check hiện tại xem `tests/test_all.py` (tăng thêm theo từng vòng sửa).

- **P0 (code) — `choose_augment` có thể trả về ô lõi chưa đọc được:** default `best = 1` khiến pick
  rơi vào slot "?" khi slot 1 chưa nhận diện và pick rơi vào ô "?" (~1/3 trường hợp 2/3 lõi).
  Đã sửa: default là slot *đã nhận diện* đầu tiên; không bao giờ trả index của ô không có apiName.
  Test [45] cover placeholder ở cả 3 vị trí.
- **P0 (code + safety + PC) — Tk hotkey đăng ký sai thread:** xem P0 ở trên (đã sửa, test [35] có guard).
- **P1 (code) — `compute_traits` chọn variant Akali sai:** context cũ trừ traits của chính unit khỏi
  union của comp nên overlap luôn bằng 0 → Akali luôn thành [K/DA]. Đã sửa: context là traits của
  các unit khác **đang trên bàn** (fallback sang comp khi bàn không cho context); lưu ý context comp
  cũng sai ở đây vì Leona trong comp True Damage Yasuo mang K/DA làm hòa 1-1. Test [46].
- **P1 (code) — `json_valid_rate` của A-B harness vô nghĩa:** validator ép mọi action về save/level/roll
  nên tỉ lệ luôn bằng 1 − fallback_rate, kể cả với plan rác. Đã sửa: chấm validity trên plan THÔ
  trước khi validate (action hợp lệ + đúng kiểu list/dict + phần tử chuỗi). Test [47].
- **P1 (code) — Fallback MetaTFT-only bỏ qua validator:** mua vào hàng chờ 9/9 đầy vẫn được gợi ý
  (đường chạy mặc định khi llama-server tắt). Đã sửa: fallback plan chạy qua `validate_and_enhance_plan`
  như plan LLM. Test [48].
- **P1 (code) — Validator chấp nhận mua trùng từ 1 ô shop:** `buy: [Galio, Galio]` với 1 Galio trong
  shop được giữ đủ và tính tiền 2 lần. Đã sửa: shop là multiset (Counter), trừ dần theo từng lần mua
  (2 ô cùng tướng vẫn mua được 2 lần — đúng luật game). Test [49].
- **P1 (code) — Validator crash TypeError với phần tử không phải chuỗi:** `buy: [[Galio]]` nổ ở
  `set(...)`. Đã sửa: clean-up chỉ giữ phần tử chuỗi ở buy/sell/in/out/front và key/value chuỗi ở
  items, kèm warning. Test [50].
- **P2 (code) — dHash debounce dùng `==`:** shimmer 1 bit reset counter mãi, baseline không promote.
  Đã sửa: so pending bằng `dhash_same` (Hamming ≤4 + checksum khớp). Test [51].
- **P2 (code) — `hud_changed` flap khi OCR trả None:** None bị coi là "đổi" nên re-OCR mãi. Đã sửa:
  None = "chưa đọc được", chỉ đổi giữa 2 giá trị thật mới tính. Test [51].
- **P2 (code) — Combine làm mất đồ thừa:** 3 bản gộp giữ 3 đồ, đồ thừa biến mất khỏi sim. Đã sửa:
  đồ thừa trả lại pool đồ chờ (chỉ khi lượt mua được chấp nhận — trial bị loại thì không leak).
  Test [52].
- **P2 (code) — Prefetch log nói quá:** "Đã tải trước vị trí hàng trước cho N đội hình" trong khi
  prefetch chỉ làm ấm cache, frontline gán sau. Đã sửa wording ở main.py + docstring.
- **P2 (code) — Sync chỉ in warning đầu tiên** trong ~41 ghi chú indexing. Đã sửa: in số lượng + 3 dòng đầu.
- **P2 (code) — Dedup bàn theo tên che đồ của bản sao thứ hai:** 2 bản cùng tướng trên bàn, chỉ bản
  đầu được thấy đồ. Đã sửa: gộp đồ của các bản trùng tên khi build `board_after_map`.
- **P2 (code) — `accepted_elsewhere` chặn cùng đồ hoàn chỉnh trên 2 tướng:** Counter đồ chờ đã ngăn
  xài trùng mảnh, check này thừa và quá chặt. Đã bỏ.
- **P2 (code) — Prompt lõi 2/3 không đánh dấu ô chưa đọc:** model có thể pick ô "?". Đã sửa:
  render `? (chưa đọc được — không chọn ô này)` + câu chọn giới hạn trong các ô đã đọc.
- **P2 (code) — Tk `event_generate` từ worker thread + `destroy` trực tiếp:** `event_generate` là
  cơ chế thread-safe theo tài liệu Tk nên giữ nguyên (ghi chú trong code); `root.destroy()` được bọc
  để mọi đường đóng đều unregister hotkey trước.

- **P0 — Tk hotkey đăng ký sai thread (safety + PC cùng phát hiện):** `RegisterHotKey(NULL, …)` gọi trên
  thread chính của Tk nhưng vòng lặp `GetMessage` chạy ở thread worker — Win32 chỉ post `WM_HOTKEY` vào
  queue của thread đã đăng ký, nên F9 ở Tk fallback **không bao giờ kích hoạt**, mà đăng ký vẫn "thành công"
  nên binding cửa sổ cũ cũng bị bỏ qua (hồi quy so với v1.3). Đã sửa: `RegisterHotKey` gọi **bên trong**
  thread message-loop, thread báo lại kết quả đăng ký qua Event (chủ thread đợi tối đa 2s), `UnregisterHotKey`
  cũng chạy trong cùng thread. Test [35] có thêm regression guard tĩnh (call `user32.RegisterHotKey` phải
  nằm sau `def _msg_loop`). Đường PySide6 không bị lỗi này (đăng ký + Qt event loop cùng main thread).
  **Vẫn cần verify trên PC thật** theo mục "Kiểm tra F9 trên PC thật" dưới đây (ép đường Tk, focus game, bấm F9) trước khi coi là xong.
- **P1-1 — Hướng dẫn llama-server:** thêm mục "Chạy llama-server" (nguồn tải, command line, vị trí model,
  output kỳ vọng, A-B test) + hint command trong message startup `[LLM] Không thấy llama-server...`.
- **P1-2 — `coach_error.log` giờ chứa traceback thật:** `run.bat` redirect stderr (`2>>`) của pip install,
  `--sync` và overlay vào log, giữ dòng timestamp làm header.
- **P1-3 — Debug crops lưu 1×:** `_save_debug` bỏ upscale 3× (OCR vẫn upscale riêng trong `_run_ocr`);
  tọa độ đo trong `debug_crops/` giờ là tọa độ thật, ghi thẳng vào `config_regions.json`.
- **P1-4 — Vùng lõi đo được ngoài vòng lõi:** `--calibrate` luôn lưu 3 ảnh vùng lõi (kèm ghi chú chạy lại
  ở 2-1/3-2/4-2 để kiểm tra chữ); chỉ OCR/match lõi khi đúng vòng lõi.
- **P1-5 — `run.bat` không force-sync mỗi lần mở:** cache có sẵn → `main.py --sync-if-stale` (chỉ tải khi
  hết TTL 12h/24h); chỉ lần đầu (chưa có cache) mới `--sync` force-refresh.
- **P1-6 — Thứ tự chạy lần đầu:** `run.bat` nhắc `--calibrate` khi chưa có `config_regions.json`
  (pause để người dùng chọn); README "Sử dụng" viết lại thành sequence 0→4 có thứ tự.
- **P1-7 — Cách thoát overlay:** PySide6 thêm Ctrl+Q (khi overlay focus) + đóng cửa sổ console; README ghi rõ.
- **P2-1 — Chống bấm F9 dồn:** cả 2 trigger (PySide6/Tk) dùng lock non-blocking — F9 trong lúc đang phân tích
  bị bỏ qua thay vì spawn thêm worker OCR+LLM chồng lên nhau.
- **P2-2 — run.bat:** dùng `python -m pip` (không dùng bare `pip`), in tên thư viện thiếu/hỏng khi gate fail,
  pip thêm `--retries 10 --timeout 60`.
- **P2-3 — Sanity OCR giờ sanitize:** vàng >300 / cấp ngoài 1–11 / vòng sai format → đặt `None` (coi như chưa
  đọc được) thay vì chỉ cảnh báo; tên shop lạ bị loại khỏi snapshot.
- **P2-4 — Lõi 2/3 không chặn lõi 3/3 cùng vòng:** gate chỉ bị tiêu thụ bởi pick đầy đủ 3/3; pick 2/3 trước đó
  vẫn cho phép pick 3/3 sau (theo dõi bằng `_last_augment_partial`).
- **P2-5 — Sanity level/stage:** giữ lại nhưng ghi rõ là defence-in-depth (parser vision đã clamp sẵn).
- **P2-6 — Đường dẫn theo thư mục script:** cache/config/debug resolve từ vị trí `main.py`, không theo CWD.
- **P2-7 — Pip lần đầu:** README + run.bat ghi rõ kích thước (~vài trăm MB) và timeout/retry.
- **P2-8 — Warm-up OCR lúc khởi động:** `warm_up_ocr()` chạy trước khi mở overlay/`--calibrate` — lần khởi động
  engine OCR đầu tiên diễn ra lúc mở coach (có thông báo), không phải ở F9 đầu tiên trong trận.
- **P2-9 — A-B harness:** in tiến độ từng state, thêm `--limit N`, lưu báo cáo dần sau mỗi variant (Ctrl+C giữ được phần xong).
- **P2-10 — Chống chạy 2 bản:** lock file `data/.coach.lock` (fcntl/msvcrt) — bản thứ hai thoát kèm thông báo rõ.
- **P2-11 — `--calibrate` cảnh báo khi chưa vào trận:** shop/vòng/vàng đều trống → in cảnh báo, đừng căn chỉnh theo ảnh đó.
- **P2-12 — Liệt kê tất cả màn hình** trong `print_screen_check` (không chỉ màn hình chính).
- **P2-13 — run.bat ưu tiên `py -3.12`** (launcher), fallback `python` (tránh Store stub).

### Sửa ở fix round 3 v1.3.1 (12/12/2026 — 3 review độc lập mới, 5 P1)

- **P1 (PC) — Sanity OCR chạy trước khi build state:** `advice_for_snapshot` từng build `state` từ snapshot thô rồi mới sanitize — vàng OCR sai 500v đã kịp cho phép mua 5v. Nay sanitize chạy trước, `state` build từ snapshot đã sanitize. Test trong `tests/test_all.py` (check hồi quy vòng sửa 3).
- **P1 (PC) — run.bat kiểm tra Python bằng output `--version`:** Store stub exit 0 nên mọi gate cũ đều lọt; nay chỉ nhận ứng viên in ra version bắt đầu bằng 3.12/3.13. Cần 1 lần xác nhận trên PC thật rằng stub đúng là exit 0.
- **P1 (PC) — Nguồn tải model LLM:** README mục "Chạy llama-server" bước 1 nay có link tải trực tiếp (`media.githubusercontent.com/.../gguf/tft-qwen3-0.6b-q8_0.gguf`), SHA-256 và kích thước; hint startup `[LLM]` cũng ghi nguồn + đầu SHA.
- **P1 (safety) — `--allow-remote-server`:** cờ CLI mới (mặc định tắt), nối vào `HybridTFTCoach(allow_remote_server=...)` khi coach.py hỗ trợ; README + help `--server` ghi rõ chỉ localhost trừ khi dùng cờ này.
- **P2 (PC) — Màn hình chính:** `print_screen_check` chọn màn hình chứa gốc (0,0) thay vì `monitors[1]`, cảnh báo khi có nhiều màn hình.
- **P2 (PC) — VCRUNTIME140.dll:** README mục cài đặt + hint khi warm-up OCR lỗi + `run.bat` kiểm tra lại import sau pip install.
- **P2 (PC) — Docs:** A-B toàn bộ ~120 lần gọi mất "vài phút đến ~30 phút tùy CPU"; cache kèm theo còn mới (ghi 11/12/2026 22:28 UTC, trong TTL lookup 12 giờ / comps 24 giờ), chạy offline được, tự tải mới khi hết TTL; model OCR đi kèm gói pip rapidocr-onnxruntime 1.4.4, không tải thêm lúc chạy (đã kiểm bằng wheel 1.4.4 — không có host tải model nào); mở coach chậm tới ~2–2,5 phút trên 4G xấu là `store.sync()` chờ timeout rồi fallback cache (sửa số từ "~1 phút" ở vòng 4: sync tối đa ~120 s khi patch đổi + prefetch tới ~24 s); số check lúc đó xem `tests/test_all.py` (lúc đó là 52; nay xem file — vòng 4 ghi tổng 95 checks).

### Sửa ở fix round 4 v1.3.1 (12/12/2026 — 3 review độc lập mới, 6 P1)

- **P1 (code) — Validator đếm trùng cap 3 đồ:** `len(held) + len(accepted) >= 3` đếm mỗi đồ 2 lần nên tướng tay không chỉ nhận tối đa 2 đồ; nay `len(held) >= 3` (held đã gồm đồ vừa nhận). Test [76] (tay không xin 3 đồ → đủ 3; đã cầm 1 xin thêm 2 → đủ 2; đã cầm 3 → 0; BiS repair vẫn gợi ý đúng 1 đồ).
- **P1 (code) — Đồ không phải chuỗi làm crash validator:** `_normalise_state` nay lọc `items` của tướng chỉ giữ chuỗi; validator/render/advise không còn raise. Test [77].
- **P1 (code) — Cache hỏng làm brick startup dù có mạng:** `_load_or_fetch` nay bắt `JSONDecodeError` ở cả 2 nhánh và tải lại từ mạng; cache hỏng + mất mạng thì báo lỗi fetch (không giấu sau lỗi JSON). Test [78].
- **P1 (PC) — run.bat từ chối Python hợp lệ:** probe cũ đọc nhầm dòng lỗi launcher (`Python 3.12 not found!`) thành version 3.12, nhánh 3.13 ghi sai `py -3.12`, không nhận 3.14+. Nay probe `:probe_py` yêu cầu đúng 2 token, token 1 là `Python`, minor 12..13 (số, chỉ chữ số), thử `py -3.12/-3.13` rồi `python` (round 5 đã bỏ `-3.14`/`-3` vì rapidocr 1.4.4 không cài được trên 3.14 — xem mục round 5). Test [88] (mô phỏng probe). Cần 1 lần chạy trên PC thật với python.org 3.13 để xác nhận run.bat nhận Python mới.
- **P1 (PC) — Quy trình kiểm tra F9 trên PC thật:** mục mới "Kiểm tra F9 trên PC thật" — 2 quy trình (PySide6 + Tk, gồm cách ép đường Tk bằng cách đổi tên thư mục PySide6) kèm tiêu chí pass/fail.
- **P1 (safety) — Docstring vision.py nói sai về model OCR:** rapidocr-onnxruntime KHÔNG tải model lúc chạy (3 file .onnx nằm trong wheel 1.4.4); docstring + thông báo lỗi `warm_up_ocr` đã sửa thành "khởi động engine OCR".
- **P2 — Các sửa khác:** chữ "tier" còn sót trong docstring `advice_for_snapshot` đã bỏ; vị trí overlay nay đọc cả đường Tk; `pick` không phải int không còn crash; lỗi khóa phiên đơn phân biệt "đã chạy rồi" vs "không tạo được khóa"; in prefetch thêm số đội hình "đã có sẵn" (`.already`); patch đổi thì xóa cache `comp_details_*`; URL server bắt buộc scheme http(s); fake `mss` trong test dọn sạch sau khi chạy suite (check [86] + cuối suite). Test hồi quy vòng 4 nằm ở [76]–[95]; tổng 95 checks, tất cả pass, demo exit 0.

### Sửa ở fix round 5 v1.3.1 (12/12/2026 — docs + vision + packaging)

- **P1 (PC) — Quy trình ép Tk fallback trong README bị gate của `run.bat` phá:** gate import ở đầu
  `run.bat` fail khi thư mục `PySide6` bị đổi tên, pip vẫn coi PySide6 là đã cài nên không cài lại,
  coach không bao giờ mở; nay hướng dẫn chạy trực tiếp `py -3.12 main.py` (bypass gate) và ghi rõ
  KHÔNG dùng `run.bat` cho lần kiểm tra này, kèm lệnh tìm đúng `site-packages` của Python mà
  `run.bat` chọn. Tiêu chí "đóng overlay rồi bấm F9" cũng sửa lại: đóng overlay chỉ xác nhận
  process thoát sạch (Windows tự giải phóng hotkey của process đã chết), còn unregister-on-close
  được kiểm bằng guard trong tiến trình (test [93]) + bước mở lại.
- **P1 (code, README) — Chuyện TTL/saved_at của cache kèm theo bị ghi sai:** cache kèm theo còn mới
  (ghi 11/12/2026 22:28 UTC), trong TTL lookup 12 giờ / comps 24 giờ — lần chạy đầu có mạng KHÔNG
  tải mới mà dùng cache có sẵn; README đã sửa ở cả mục "Sử dụng" bước 0 và bullet round 3.
- **P2 — Số liệu README lỗi thời:** prefetch `comp_details` nay là top 15 đội (v1.3 là 10); Tk
  fallback từ v1.3.1 dùng `RegisterHotKey` toàn cục, binding cửa sổ chỉ là dự phòng cuối; bullet
  round 3 về "không ghi số cứng" chỉ đúng ở lúc đó (52 checks; vòng 4 ghi tổng 95).
- **P2 — Python 3.12–3.13 (không phải 3.12+, không có 3.14):** `rapidocr-onnxruntime` 1.4.4 — bản
  mới nhất trên PyPI tính đến 12/12/2026 — yêu cầu Python <3.13 nên pip không cài được trên 3.14;
  `requirements.txt` ghim `==1.4.4` có chủ ý (bản duy nhất đã verify wheel); probe `run.bat` cũng
  giới hạn ở 3.13.
- **P2 — LICENSE:** thêm file `LICENSE` (MIT, Copyright (c) 2026 Nguyen Khac Van); tọa độ
  TFT-OCR-BOT trong `regions_reference.json` chỉ là dữ kiện tham khảo có ghi nguồn, không phải code copy.
- **P2 — Giới hạn đã biết (validator):** hai bản sao cùng tướng chia chung ngân sách 3 đồ vì đồ được
  key theo tên tướng (xem mục "Giới hạn").
- **P2 — UNC:** ghi rõ giải nén ra ổ local, không chạy từ ổ mạng (UNC) vì `run.bat` không đổi được
  thư mục hiện tại từ đường UNC.
- **P2 (code) — `vision.py` `_run_ocr`:** custom `ocr_fn` trả về không phải chuỗi nay được ép về
  `""` thay vì làm crash `fuzzy_match_*`/`parse_*`.

### Sửa sau 3 vòng tự kiểm round 5 v1.3.1 (12/12/2026 — code PASS, PC FAIL 1 P1, safety FAIL 2 P1)

- **P1 (PC) — Lệnh llama-server trong README chạy sai trên PowerShell:** lệnh trần `llama-server -m C:\...`
  báo "not recognized" vì PowerShell không tìm lệnh trong thư mục hiện tại, và đường dẫn mẫu
  `C:\tft-vn-coach\models\` không khớp máy giải nén chỗ khác. Nay ghi dạng PowerShell
  `.\llama-server.exe -m <đường-dẫn-tới-file-model>\...` + dạng cmd, gợi ý giải nén coach ra
  `C:\tft-vn-coach` ở bước 0; hint lúc khởi động trong `main.py` cũng đổi sang dạng PowerShell.
- **P1 (safety) — Số check trong README lỗi thời:** mục "Kiểm thử" vẫn ghi 95 checks; nay là **115 checks** ([96]–[115] vòng sửa 5).
- **P1 (safety) — Cảnh báo Riot bị chôn và có điều kiện:** dòng "không dùng tài khoản chính cho tới khi
  đã chạy ổn" vô tình cho phép dùng acc chính khi ổn. Nay có cảnh báo nổi bật ngay đầu README (chỉ test
  tài khoản phụ, không bao giờ tài khoản chính) và dòng Giới hạn đã bỏ điều kiện đó.
- **P2 (code) — Port của `--server` không được kiểm tra:** `http://127.0.0.1:abc` / `:99999` từng được
  chấp nhận rồi lặng lẽ báo "server offline". Nay `_validate_server_url` từ chối port không phải số /
  ngoài 1–65535. Test [106].
- **P2 (code) — `match_best_comp` / `suggest_craftable_bis` với đầu vào rác:** phần tử không phải chuỗi
  trong `owned` gây TypeError; chuỗi trần làm `held`/`waiting` bị coi là rỗng nên gợi ý cả đồ đã cầm.
  Nay lọc chuỗi + coi chuỗi trần là 1 phần tử. Test [101].
- **P2 (code) — Gate lõi chấp nhận danh sách 4 ô:** `augment_gate_ok` / `advise_augment_partial` chỉ lọc
  non-dict mà không kiểm tổng số ô. Nay yêu cầu đúng 3 ô. Test [102].
- **P2 (code) — `--server` sai in traceback trần:** `build_coach` trong `main.py` nay bắt `ValueError`
  và in lỗi gọn rồi thoát 1. Test [85].
- **P2 (code) — `cluster_id` không kiểm tra:** id cluster đi vào cache key + URL; nay chỉ nhận id toàn
  chữ số (dữ liệu live là "430000"…) và bỏ qua kèm ghi chú nếu khác. Test [84].
- **P2 (code) — Prefetch lỗi bị nuốt lặng:** `main.py` nay in 1 dòng khi prefetch `comp_details` thất bại
  (hàng trước vẫn trống như cũ, nhưng có dấu vết).
- **P2 (PC) — Gate phụ trong `run.bat` vẫn nhận 3.14:** `sys.version_info >= (3, 12)` không có trần;
  nay `(3, 12) <= sys.version_info < (3, 14)`. Test [88].
- **P2 (PC) — `run.bat` không chạy được từ đường UNC:** `cd /d %~dp0` gãy trên UNC với lỗi khó hiểu;
  nay có guard chặn ngay đầu file kèm hướng dẫn copy về ổ local. Test [88].
- **P2 (PC) — Khóa phiên đơn cầm quá muộn:** `main.py` từng sync/prefetch/warm-up xong mới khóa, lần chạy
  thứ hai kẹt tới ~2 phút trên 4G yếu mới báo "đã chạy rồi". Nay khóa ngay sau khi parse args (chỉ đường
  overlay; `--sync`/`--demo`/`--calibrate` không bị khóa). Test [42].
- **P2 (PC) — Tk fallback mất hotkey toàn cục mà không báo:** Win32 đăng ký thất bại nhưng binding cửa sổ
  thành công thì F9 chỉ hoạt động khi overlay focus, trong khi overlay vẫn ghi "Nhấn [F9]". Nay hiện
  cảnh báo trong overlay + console. Test [92].
- **P2 (PC) — Tuyên bố "chặn RC" nói quá:** `3.12.0rc1` thật có minor là `12` nên vẫn được nhận (vô hại —
  pip vẫn cài được rapidocr 1.4.4 trên Python 3.12 RC); guard chỉ loại minor không phải số thuần. Đã sửa
  chú thích trong `run.bat` + test. Test [110].
- **P2 (PC/safety) — Ghi chú README:** tiêu chí đóng overlay trong mục kiểm tra F9 nay có lệnh
  `tasklist | findstr python.exe` để kiểm chứng; mục cache kèm theo ghi rõ mốc hết hạn và cách xử lý khi
  cài muộn; TTL theo mtime có ghi chú về rủi ro khi giải nén lại; ghi chú GPL trong `LICENSE` mở rộng
  sang tọa độ JinChanChanTool; roadmap v1.4 "drag-to-draw" ghi rõ chỉ để vẽ vùng đọc lúc căn chỉnh.
- **Đã verify lại:** rapidocr-onnxruntime 1.4.4 vẫn là bản mới nhất trên PyPI (kiểm live 12/12/2026,
  `requires_python <3.13,>=3.6`).

## Checklist phát hành (chạy trước khi đóng gói bản mới)

1. Chạy `python build_set.py --set 19` của tftkit (repo nkhoit/tftkit) để validate dữ liệu Set 19 (tướng/tộc/đồ/công thức) trước khi đóng gói — không chạy lúc user dùng. TFT_DDragon chỉ là tham khảo, không license — không copy dữ liệu của nó.
2. Chạy `python3 tests/test_all.py` — tất cả check phải pass; chạy `python main.py --demo` — phải exit 0.
3. Kiểm tra `regions_reference.json` còn khớp với tọa độ coach (không tự đè tọa độ).
4. Ghi changelog vào README, bump version trong `tft_vn_coach/__init__.py`.

## Thay đổi ở v1.6.5 — Lớp Vẽ Đè Sàn Đấu 28 Ô Hex & Tự Nhận Diện Túi Trang Bị Set 19 (13/12/2026)

Bổ sung đúng theo bản thiết kế `Cải tiến giao diện lớp phủ TFT VN Coach` & mẫu duyệt trực quan `MAU-LOP-PHU-TFT.html` ngày 13/12/2026 (giữ nghiêm **100% Chỉ Đọc Màn Hình / Read-Only thuần**, 0 `SendInput`, 0 `OpenProcess` — an toàn trước Riot Vanguard):

- **Lớp vẽ đè sàn đấu 28 ô hex (4 hàng × 7 cột) trên Lớp 1 (`overlay_state.py`, `overlay_v16.py`, `vision.py`):**
  - Hiệu chuẩn phối cảnh 3D trực tiếp từ 28 ô lục giác phát sáng trên ảnh trận thật VN 1920×1080 (`live_02_164111_s3_5.png`, sai số ±0,5 px; tùy chỉnh qua `arena_hex_rows` trong `config_regions.json`).
  - Vẽ **phủ full toàn bộ 28 ô hex (4×7)** bằng vòng lục giác rỗng (`QRegion` ngoại trừ phần lõi → không che mô hình tướng 3D): các ô trống kẻ khung lưới mảnh màu xanh lam dịu để thấy trọn ranh giới bản đồ, còn **đủ toàn bộ 7–9 tướng của đội hình** đặt đúng theo tọa độ thật `cell_1..cell_28` từ MetaTFT `comp_details` (`★Carry` xanh ngọc đậm, `ĐẶT Tank` vàng hổ phách, tướng tuyến giữa/sau xanh dương), đồng bộ nút **`⇄ Lật gương`**, xuyên chuột hoàn toàn và `WDA_EXCLUDEFROMCAPTURE=True`.
  - **Tự ẩn thông minh:** `detect_combat_phase()` (3 tín hiệu trực giao: thanh tiến trình trên cùng + bảng Sát thương + thanh máu đỏ tướng đối thủ viền đen `count_enemy_hp_bar_rows`, đo thật **56/56 = 100%** trên 5 trận thật kể cả khi đóng bảng Sát thương, kiểm tra live mỗi 1,5 s) tự ẩn sàn hex ngay khi giao tranh bắt đầu, khi chọn lõi (`2-1`/`3-2`/`4-2`), hoặc vòng đi chợ (`X-4`), và tự hiện lại ở pha chuẩn bị. Bật/tắt độc lập qua ô **`Sàn đấu 28 hex`** trong cài đặt Lớp 3 (lưu vào `overlay_layout.json`).
- **Nhận diện tự động túi trang bị 10 ô bên trái Set 19 (`tft_vn_coach/item_bench.py`, mẫu `zhansan379/jcc_s18`):**
  - Hiệu chuẩn lại riêng cho client VN standalone 1920×1080 (**10 ô dọc**, `x0=13, y0=261, 38×38, pitch=54`), đồng bộ **171 icon trang bị Set 19** chính thức từ Riot Data Dragon `16.24.1` vào 1 file nén `data/templates/item_icons.npz` (830 KB; offline/thiếu file tự chạy êm không lỗi).
  - Bộ khớp 3 đặc trưng batch BLAS (`0,42` NCC xám + `0,30` histogram HSV + `0,28` lưới khối 3×3, ngưỡng `0,55`) + nhận diện huy hiệu số stack vàng (`has_stack_badge` cho Nam Châm Ma Thuật / Búa Rèn kể cả màn tối) + báo trung thực **`?`** khi ô có đồ nhưng không khớp chắc chắn (không bao giờ bịa tên trang bị).
  - **Đo thật trên 6 khung trận thật VN (`1-4`, `2-1`, `3-2`, `3-5`, `4-3`, và màn chọn lõi `2-1` làm tối):** chính xác **60/60 ô (27/27 trang bị + 33/33 ô trống = 100,0%)** · tốc độ **`6–10 ms`** khi đổi túi đồ, **`0,87 ms`** khi túi đồ không đổi (cache `same_pixels` trên dải `46×536`).
- **Badge neo túi đồ Lớp 1 + Hàng đợi đồ tự động trên Lớp 2 (`overlay_state.py`, `overlay_v16.py`, `main.py`):**
  - Neo viền phát sáng vàng + pill **`GHÉP TRƯỚC → Carry`** ngay cạnh 2 mảnh tạo món BiS ưu tiên #1, **`GẮN Carry`** cạnh đồ hoàn chỉnh BiS đang chờ, **`★ ẤN BÀI`** cạnh Ấn trùng hệ bài đang ghim, và thẻ xám nét đứt **`?`** cạnh ô chưa đọc chắc (bật/tắt qua **`Badge túi đồ`** ở Lớp 3).
  - Bổ sung dòng tóm tắt **`🎒 Đồ: ... · Contested: ...`** gọn ngay trên Lớp 2 (đúng bố cục `MAU-LOP-PHU-TFT.html`), hiển thị mảnh tự đọc Set 19 trong tab `Đồ` (cộng dồn với chip thêm tay nếu cần), và tự truyền mảnh thật vào `waiting_items` cho **F8 Qwen3 LLM**.
  - Vá lỗi `V15LiveSession.on_select_pin()` gọi đúng `pin_comp_id()` khi bấm nút ghim nhanh Top 3 trên Lớp 2 và nâng `_hud_region_cache` sang so khớp từng pixel `same_pixels` (~0,04 ms, loại hoàn toàn va chạm `2-3`/`3-2` và `Cấp 4`/`Cấp 5` khi chuyển vòng).
- **Đóng gói zip v1.6.5:** loại trừ toàn bộ file runtime/cache/log/ảnh (gồm cả `data/templates/item_icons.npz`). Kiểm chứng giải nén sạch: **206/206 PASS** (`--offline`) + `--demo` exit 0.
  - Bản phát hành `tft-vn-coach-v1.6.5.zip` (26 file, `390,806 bytes`): `MD5 = 7ff17b687b5df347e769ced6adcdc967` (`SHA-256 = a3dd437cfecc6e2a7b4003134e0844c14e2d07eb4b9e10a4e1950fb450e4bd3a`) · Test từ bản giải nén sạch: **206/206 PASS** (`--offline`, không cần `data/templates/`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.6.5.md5.txt`.)*

## Thay đổi ở v1.6.4 — Tối Ưu Hiệu Suất Đọc, RAM, CPU & Độ Chính Xác OCR Từ 40 Repo Mẫu (13/12/2026)

Tổng hợp & chọn lọc các kỹ thuật đo thực tế hiệu quả nhất trên phần cứng thật (`Intel i5-9300H 4c/8t · 16 GB RAM`) từ 40 repo tham khảo (`reference-repos/` + `reference-repos-cu/`):

- **Nạp thuần `TextRecognizer`-only & khóa luồng ONNXRuntime chống spin-wait (`vision.py`, tham khảo `fancy1026_tft-harness` & `iWorkers_TFT_auto_pick`):**
  - Bỏ nạp 2 model ONNX không dùng (`det` + `cls`), khóa `intra_op_num_threads = min(4, cpu//2)`, `inter_op_num_threads = 1`, tắt busy-wait **`session.intra_op.allow_spinning = "0"`**.
  - **Đo thật trên PC:** khởi động OCR **`311,8 ms → 125,7 ms` (nhanh hơn 2,5×)** · RAM OCR **`122,0 MB → 102,7 MB` (giảm `-19,3 MB`)** · OCR 5 ô shop **`178,8 ms → 80,8 ms` (nhanh hơn 2,2×)** · **0% CPU quay vòng rảnh** cạnh game TFT & `llama-server`.
- **Khớp Template 1-SGEMM BLAS cho toàn bộ 5 ô shop (`templates.py` + `vision.py`, tham khảo `fancy1026_tft-harness` `mat @ vec`):**
  - Pre-cache ma trận chuyển vị liên tục `_templates_norm_T` + `sliding_window_view` + `match_shop_slots_batch()` chấm toàn bộ 5 ô × 25 dịch chuyển × 94 tướng trong **1 phép nhân ma trận BLAS duy nhất** (không tạo `ThreadPoolExecutor` mỗi lượt).
  - **Đo thật trên PC:** **`73,59 ms → 7,75 ms` (nhanh hơn 9,5×)** với điểm NCC khớp chính xác đến 3 chữ số thập phân.
- **Bộ nhớ đệm pixel `InMemoryOcrMemo` & `same_pixels` thích ứng ánh sáng (`vision.py`, tham khảo `fancy1026_tft-harness`):**
  - Lưu tối đa 160 mẫu/nhóm trong RAM (`< 1,5 MB`, 0 ghi ổ đĩa), dùng chung bucket `"shop"` cho cả 5 ô (thấy `Swain` ở ô 1 xong sau này ra ô 4 khớp ngay trong **`0,08 ms`** thay vì `16 ms`), áp dụng cho `gold/xp/stage/hp/shop/trait` (chặn lưu `level`/rỗng/độ tin cậy `< 0,85`), đồng thời loại bỏ tính trùng `dhash_image` 2–3 lần/khung.
  - **Đo thật trên ảnh trận thật 1920×1080:** khung lạnh đầu `3-5` **`1.295 → 491,5 ms` (2,6×)** · khung phục hồi sau Sell Bar **`221,1 → 74,1 ms` (`ocr = 4,0 ms`)** · khung ổn định **`55,9–58,3 ms` (`ocr = 2,1 ms`)** · khung roll lặp lại `OcrMemo` chỉ **`23,8 ms`** cho shop+HUD.
- **Tăng độ chính xác OCR 2 biến thể (Variant-2 lazy rescue) & khớp lõi tiếng Việt (`vision.py`, tham khảo `iWorkers_TFT_auto_pick`, `ZhongliangGuo_TFT-Copilot`, `BrickComp`):**
  - Thêm `preprocess_inverted_contrast()` (đảo chữ trắng nền tối → chữ đen nền sáng + kéo dãn tương phản `[10..245] → [0..255]` không nhị phân hóa gắt) chỉ kích hoạt khi lượt OTSU chính không khớp (0 ms phụ trội lúc đọc chuẩn), cứu thẻ 5v ánh vàng / lõi Kim Cương / dấu tiếng Việt mảnh.
  - Chuẩn hóa ký tự `十` / `﹢` cuối tên lõi → `+` và bổ sung hệ số **Dice bigram** kết hợp Jaro-Winkler khi nhận diện tên lõi tiếng Việt.
- **Đóng gói zip v1.6.4:** loại trừ toàn bộ file runtime/cache/log/ảnh. Kiểm chứng giải nén sạch: **204/204 PASS** (`--offline`) + `--demo` exit 0.
  - Bản phát hành `tft-vn-coach-v1.6.4.zip` (25 file, `367,939 bytes`): `MD5 = e489df6b18bac9035822b43a3ea2b0c6` (`SHA-256 = ef5d924e222a8ff2ba7fb3dc6a1a6ee176b97cd99274b11634d42b539b390c0d`) · Test từ bản giải nén sạch: **204/204 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.6.4.md5.txt`.)*

## Thay đổi ở v1.6.3 — Vá 5 Lỗi Trận Thật Từ Dữ Liệu Realtime Stage 3-5 & 4-3 (13/12/2026)

- **Chống nhiễm độc cache dHash shop khi kéo bán tướng (`vision.py`):**
  - Trước đây khi người chơi kéo tướng xuống thanh `"Bán được X vàng"` trong 1 khung hình, `_last_shop_result` bị ghi đè thành `[]` trong khi `_last_shop_hash` vẫn giữ hash của shop cũ, khiến các khung sau khi nhả tướng bị trả về shop rỗng `[]`. Đã khóa bất biến: chỉ cập nhật `_last_shop_result` / `_last_shop_slots` khi baseline thực sự đồng bộ và không bao giờ dùng tắt cache rỗng `[]` → phục hồi tức thì 5/5 thẻ shop ngay khung kế tiếp.
- **Giữ ổn định chỉ số Máu (HP) khi bấm xem tướng (`vision.py`):**
  - Khi bấm phải xem chỉ số/đồ của tướng (Champion Inspector), bảng thông tin tướng đè lên bảng điểm HP bên phải làm HUD nhảy `77 → ?`. Đã bổ sung giữ tạm HP hợp lệ trong **đúng vòng hiện tại** khi vòng tròn vàng bảng điểm tạm bị che (tự xóa sạch ngay khi sang vòng mới sau giao tranh) → giữ chuẩn `77` trên 9/9 khung `3-5`.
- **Tối ưu cache cột Tộc/Hệ trái (`traits_ms` `197,8 ms → 2,2 ms`) & chống mờ (`vision.py`):**
  - Chỉ tính chữ ký `BOX` 8×4 trên dải tên chữ `(y0..y0+25, x=0..118)` và chỉ so sánh các dòng đang có hệ + 1 dòng canh gác (bỏ hoàn toàn nhiễu mặt nước sàn đấu ở dòng trống số 8+ → **100% cache hit `2,2–4,9 ms`** thay vì vọt `152–198 ms`).
  - Không dừng đọc sớm chỉ vì 1 dòng bị che (`misses >= 2`), hạ `TRAIT_SLOT_MIN_STD = 4.5` và tự động kéo dãn tương phản cho vùng chữ Tộc/Hệ và Lõi bị tối mờ (vd khi đặt overlay trong suốt đè mép trái) → đọc đủ 8/8 hệ trên khung `4-3` thực tế.
- **Cảnh báo chính xác khi shop có bài nhưng thiếu vàng (`coach.py`, `overlay_state.py`):**
  - Trước đây khi có tướng `LÕI`/`THUỘC BÀI` trong shop nhưng chưa đủ vàng (vd `Thresh` 4v ở ô 5 lúc còn 3 vàng), hộp Directive và Dòng 1 báo nhầm `"Shop không có bài"`. Nay đổi sang cảnh báo màu hổ phách **`CÓ BÀI THIẾU VÀNG: Ô 5 Thresh (thiếu 1v)`** kèm gợi ý *"Cân nhắc bán tướng ghế thừa hoặc khóa shop để giữ bài"*, đồng thời sửa lỗi dấu ngoặc kép `((thiếu 1v))` trong `Log AI`.
- **`advice_for_snapshot_v15` tự đủ trường HUD (`main.py`):** tự điền `gold`, `gold_known`, `hp`, `level`, `xp`, `xp_max`, `active_traits` trên mọi nhánh trả về.
- **Đóng gói zip v1.6.3:** loại trừ toàn bộ file runtime/cache/log/ảnh. Kiểm chứng giải nén sạch: **203/203 PASS** (`--offline`) + `--demo` exit 0.
  - Bản phát hành `tft-vn-coach-v1.6.3.zip` (25 file, `360,278 bytes`): `MD5 = 79adb014e1874b2d4a5033d848b370f1` (`SHA-256 = 5083ed24235812349d14f48664cf98c3e50400998f82e4c96b116670886dcdbf`) · Test từ bản giải nén sạch: **203/203 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.6.3.md5.txt`.)*

## Thay đổi ở v1.6.2 — Phản Ứng Roll Siêu Nhanh, UI Mượt 30 FPS Không Nhấp Nháy, Bảng Log Suy Luận AI & Chuyển Phím F10 → F5 (13/12/2026)

- **Phản ứng khi bấm `D` roll nhanh hơn gấp 2,3× và không lưu bóng mờ badge cũ (`watcher.py`, `vision.py`, `templates.py`, `main.py`):**
  - **Poll burst thích ứng (`SettleWindowWatcher`):** khi phát hiện shop vừa thay đổi, watcher tự tăng nhịp kiểm tra lên **`65 ms`** trong 2 giây + giảm `cooldown_s` từ `0,50 s` xuống **`0,20 s`** (hết roll tự trở về `200 ms` giữ CPU thấp `<2%`).
  - **Xóa badge cũ tức thì (`on_shop_changing`):** ngay tick đầu tiên shop bắt đầu đổi khi người chơi bấm `D`, Lớp 1 lập tức ẩn badge shop cũ để không bị dính nhãn cũ đè lên 5 thẻ mới trong lúc chờ settle/OCR.
  - **Tối ưu đường nóng OCR + Template (`vision.py`, `templates.py`):** pre-cache mảng `float32` cho 94 template một lần khi nạp, khớp 5 ô shop song song qua `ThreadPoolExecutor(5)` + cache theo từng ô (`_slot_template_cache`, `_slot_ocr_cache`) + cache từng vùng HUD (`_hud_region_cache`) + cache **từng dòng** cột Tộc/Hệ trái (`_trait_row_cache` lọc chữ trắng trung tính). Đo thật trên chuỗi 3 khung roll liên tiếp (`live3_01..03`, 1920×1080): **`roll2` giảm từ `251,7 ms` xuống `108,4 ms` (nhanh hơn 2,3×; `template_ms = 21,3 ms`, `traits_ms = 2,8 ms`)**, `roll3` giảm từ `571,5 ms` xuống `359,2 ms`.
- **Độ mượt UI 3 lớp nâng cao — hết nhấp nháy DWM khi roll (`overlay_v16.py`):**
  - **Lớp 1 (`AnchoredOverlayWindow`):** thêm diff-cache `_last_mask_key` trước khi gọi `setMask()` (loại bỏ hoàn toàn hiện tượng nhấp nháy DWM mỗi 1,5 s khi không đổi vùng vẽ) và nâng hoạt ảnh viền phát sáng quanh thẻ cần mua từ 15 FPS lên **30 FPS (`33 ms`)**.
  - **Lớp 2 (`InteractiveCoachWindow`):** cập nhật trạng thái sáng/mờ của Strip portrait **tại chỗ** (không hủy & tạo lại 7 thẻ widget + 3 nút Top-3 sau mỗi lần roll) và chỉ tính lại chiều cao cửa sổ khi thực sự cần.
- **Thêm bảng `Log AI` thể hiện suy luận chi tiết của AI (`coach.py`, `overlay_state.py`, `overlay_v16.py`):**
  - Thêm tab thứ 6 **`Log AI`** trong ngăn mở rộng (`Gọn | Bàn cờ | Đồ | Odds | Lõi | Scout | Log AI`), tự động lưu dòng thời gian tối đa 40 lượt gần nhất (có chống trùng lặp, đếm `N/M lượt`, nút **`Tất cả` / `Chỉ LLM`**, nút **`Xóa`**).
  - Hiển thị phân màu rõ ràng giữa lượt suy luận **`⚡ RULE+META`** (đội hình đang theo, phân tích từng ô shop `LÕI/THUỘC BÀI/★CẶP`, mốc kinh tế & lãi kế, cảnh báo pivot) và lượt **`✨ QWEN3 LLM`** (kèm đầy đủ chuỗi suy luận `llm_reasoning_full` tách từ `reasoning_content` khi bấm `F8` ở cả màn chọn lõi lẫn vòng thường, cộng plan sau Validator).
- **Chuyển toàn bộ chức năng phím `F10` sang `F5` (`overlay.py`, `overlay_v16.py`, `main.py`):**
  - **`F5`** mở khóa/khóa xuyên chuột, kéo vị trí & thao tác các tab (thay `F10`).
  - **`Shift+F5`** tắt ứng dụng ngay lập tức từ bất kỳ đâu (thay `Shift+F10`).
  - Bộ 6 phím tắt Win32 hoàn chỉnh: **`F9`** cập nhật · **`F8`** LLM · **`F7`** pin Top 3 · **`F6`** ẩn/hiện · **`F5`** kéo/tabs · **`Shift+F5`** tắt.
- **Đóng gói zip v1.6.2:** loại trừ toàn bộ file runtime/cache/log/ảnh. Kiểm chứng giải nén sạch: **202/202 PASS** (`--offline`) + `--demo` exit 0.
  - Bản phát hành `tft-vn-coach-v1.6.2.zip` (25 file, `356,430 bytes`): `MD5 = 8316bcce6ce60ad55a50e6aa0faebad9` (`SHA-256 = ff38070f5cc43014d247d2b6e4ceb8b43964782b224ab39b3dbfbb5e308ab06b`) · Test từ bản giải nén sạch: **202/202 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.6.2.md5.txt`.)*

## Thay đổi ở v1.6.1 — Gỡ bỏ Auto (100% chỉ đọc màn hình), Tối ưu UI 3 lớp không che khuất & Vá triệt để LLM chọn lõi (13/12/2026)

- **Gỡ bỏ hoàn toàn mô-đun Auto (`auto_engine.py` đã xóa, 0 `SendInput`, 0 `OpenProcess`):**
  - Sau khi kiểm chứng trực tiếp trên trận thật cho thấy Riot Vanguard (`vgk.sys`) chặn Win32 chuẩn `SendInput(INPUT_MOUSE)` với mã lỗi `87`, Coach loại bỏ hoàn toàn mọi thành phần Auto/click/phím tắt `ESC` động để quay về **100% trợ lý chỉ đọc màn hình (Read-Only thuần)**, khóa cứng bằng test `[199/201]` và kiểm định cơ học Cửa 1.
- **Vá triệt để lỗi LLM chọn lõi (`F8` ở vòng `2-1`/`3-2`/`4-2`, `coach.py` + `main.py` + `overlay.py` + `overlay_v16.py`):**
  - **Sửa 3 nguyên nhân gốc khiến F8 chọn lõi từng hỏng:** (1) `ask_llm_if_fresh()` trước đây luôn gọi `advise_round()` (prompt shop) thay vì `advise_augment_llm()`, (2) `_normalise_state` đổi `gold=None` thành `0` trước khi tính `start_hash` khiến mọi lượt F8 trên màn lõi đều bị hủy nhầm vì lệch `state_hash`, (3) `render_augment_prompt()` còn thẻ XML `<TFTCurveTable .../>` và bỏ qua `reasoning_content` tách riêng của Qwen3 trên `llama-server`.
  - **Sau khi vá (đo thật trên `llama-server` Qwen3-0.6B):** F8 trên vòng `2-1` (**3,96 s**) và `4-2` (**4,17 s**) trả đúng `mode="augment_pick"`, chọn hợp lệ 1 trong 3 lõi, giữ nguyên lý do tiếng Việt, tự lọc ô `?` ở chế độ 2/3, và đóng khung sáng **`★ LLM CHỌN`** ngay trên thẻ lõi Lớp 1 + hộp Directive Lớp 2 + tab `Lõi`.
- **Hoàn thiện & loại bỏ mọi sai lệch hiển thị Lớp phủ hướng dẫn 3 lớp (đã kiểm chứng pixel trực tiếp trên ảnh trận thật 1920×1080):**
  - **Lớp 1 (`overlay_state.py`, `overlay_v16.py`):**
    - Dời nhãn shop từ `y=902` (từng đè lên thanh tỉ lệ roll, ô Vàng `101` và nút Khóa shop) vào **mép trên sạch bên trong từng thẻ shop (`y=931..953`)** → **0 px che khuất HUD game**; thu gọn nhãn `BỎ` thành pill nhỏ góc phải và **ẩn sạch ô shop đã mua (`tag == "—"`)**.
    - Dời banner tier lõi `S/A/B/C/D` từ `y=484` (từng đè loa 3D) lên **phía trên 3 thẻ lõi (`y=218`, cao 44 px)** + vẽ khung phát sáng 4 px quanh thẻ **`★ LLM CHỌN`** / **`★ HỢP BÀI`**.
  - **Lớp 2 & Lớp 3 (`overlay_v16.py`, `templates.py`):**
    - Thêm ảnh chân dung **màu RGB đầy đủ từ Data Dragon** (`data/templates/portraits_rgb.npz`, 94 tướng) cho Strip đội hình.
    - Thêm **thanh chọn nhanh Top 3 đội hình** bấm ghim/bỏ ghim trực tiếp ngay dưới Strip (đồng bộ `F7`), **tooltip từng ô Hex** trên tab `Bàn cờ`, **chip gỡ từng mảnh đồ (`Kiếm ×`) + đồ thay thế** trên tab `Đồ`, nút **`✨ Hỏi LLM chọn lõi (F8)` + hộp lý do Qwen3** trên tab `Lõi`, kích hoạt **mờ khi giao tranh (>15 s đứng shop)**, và vá triệt để lỗi co bẹp Strip khi chuyển tab `QStackedWidget`.
- **Vá lỗi trận thật `detect_shop_ui` khi có lượt roll miễn phí (`watcher.py`):**
  - Khi người chơi có lượt roll miễn phí (từ lõi/hũ vàng), nút `"Đổi lại 0"` chuyển sang viền bạc khiến kiểm tra xu vàng cũ trả `False` làm watcher ngừng cập nhật. Đã bổ sung nhánh kiểm tra kết hợp viền tối nút Đổi lại + viên Vàng trung tâm → chính xác **51/51 (100%)** ảnh trận thật (32 shop gồm cả roll miễn phí, 13 chọn lõi, 6 đi chợ/tải trận).
- **Đóng gói zip v1.6.1:** loại trừ toàn bộ file runtime/cache/log/ảnh. Kiểm chứng giải nén sạch: **201/201 PASS** (`--offline`) + `--demo` exit 0.
  - Bản phát hành `tft-vn-coach-v1.6.1.zip` (25 file, `347,482 bytes`): `MD5 = b65024eae2d0557b762c8a940c37767c` (`SHA-256 = 3c5000b230e4f41bad38f372625a2bf8f46a42c013d0f1326dc1d1f68fa96ff8`) · Test từ bản giải nén sạch: **201/201 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.6.1.md5.txt`.)*

## Thay đổi ở v1.6.0 — Lớp phủ tương tác 3 lớp (lịch sử, 13/12/2026)

Nâng cấp giao diện từ hộp text 4 dòng v1.5 sang **lớp phủ tương tác 3 lớp** (tham khảo & tổng hợp từ `BrickComp`, `hexlens`, `JinChanChanTool`, `Amberstone`, `TftCoaching`, `smart-tft-companion`, `HamieXD`, `HexForge/Vankata03`, `trungdq99`, `akkaz`, `iWorkers_TFT_auto_pick`, `jfd02_TFT-OCR-BOT`, `fancy1026_tft-harness`; giữ `--simple-overlay` nếu muốn dùng lại bản 4 dòng):

- **Lớp 1 — Badge neo thẻ & viền sáng chuyển động (`overlay_v16.py` `AnchoredOverlayWindow`):**
  - Nhãn màu neo ngay trên 5 ô shop: `LÕI` (xanh lá), `THUỘC BÀI` (vàng), `GIỮ MÁU?` (cam), `BỎ` (xám) + `★CẶP` + đếm bể tướng còn lại (`Bể 14 (-4)`) + đếm ngược Auto nếu đang xếp hàng mua.
  - Viền neon phát sáng chảy quanh thẻ shop mục tiêu cần bắt + **mũi tên nét đứt `from_xy → target_xy`** chỉ hướng xếp bàn (`Auto-position`) / gắn đồ (`Auto-item`) (dùng `QRegion.setMask` + `WDA_EXCLUDEFROMCAPTURE=True`, **vô hình 100% trước `mss`**, CPU đo thật chỉ **0,26%** trên 8 nhân).
  - Badge tier lõi `S/A/B/C/D` màu + `★ HỢP BÀI` neo thẳng trên 3 thẻ lõi ở `2-1`/`3-2`/`4-2`; tự ẩn hoàn toàn bằng `hide()` khi chuyển cảnh/đi chợ; dữ liệu cũ (>18 s) tự chuyển thành tag xám nét đứt (`CŨ`).
- **Lớp 2 — Panel chính gọn nhẹ (1 liếc ≤ 1,5 giây) + 6 Tab mở rộng:**
  - 6 badge HUD màu: `Vòng`, `Vàng`, `Máu`, `Cấp`, `XP`, `Lãi kế` (không đọc được hiện trung thực `?`).
  - **1 hộp Directive Econ nổi bật duy nhất** (khẩn cấp `HP ≤ 35` > cảnh báo Pivot > Lên cấp/Roll/Mua/Giữ vàng kèm lý do bằng số).
  - **Strip comp portrait** (ảnh Data Dragon + viền màu theo giá 1–5v + sao đích `★`/`3★` + hover xem BiS tiếng Việt; sáng khi có trong shop/hệ kích).
  - **1 ngăn mở rộng duy nhất (6 tab):** `Bàn cờ` (lưới Hex 4×7 + nút **`⇄ Lật gương`** + tộc/hệ), `Đồ` (bấm chọn mảnh → hàng đợi ghép **BiS ngay + đồ thay thế ghép được** + BiS carry tiếng Việt), `Odds` (bảng tỉ lệ Set 19 cấp 3–10 + bể tướng + đường cong lên cấp), `Lõi`, `Scout` (đếm bản đối thủ `-`/`+` tính bể còn lại & rủi ro Contested + cảnh báo Pivot), `Auto`.
- **Lớp 3 — Pill thu gọn + điều khiển & nhớ bố cục (`overlay_layout.json`):**
  - Thu gọn 1 bấm thành thanh Pill nhỏ (`A · Comp · 3-2 · 45v · ♥97`); phím tắt toàn cục **`F6`** ẩn/hiện toàn bộ (dùng `hide()`, không dùng `alpha=0`), **`F10`** khóa/mở xuyên chuột & kéo/resize, **`Shift+F10`** tắt ngay, slider **Độ mờ (`45–100%`)** + **Tỉ lệ (`0,70–1,60×`)**, **mờ bớt khi giao tranh (>15 s đứng shop)**, nháy viền 1 lần khi dữ liệu đổi.
- **Mô-đun AUTO tách riêng (`tft_vn_coach/auto_engine.py`, mặc định TẮT, chỉ tài khoản phụ):**
  - Công tắc tổng **AUTO** (mặc định **TẮT**) + 6 công tắc con (`Auto-buy`, `Auto-roll/level`, `Auto-augment`, `Auto-position`, `Auto-item`, `Auto-queue`); hỗ trợ cờ CLI tùy chọn `--auto-dry-run`, `--auto-live`, `--auto-all`.
  - **Bật sẵn chế độ DRY-RUN** (chỉ vẽ khung/mũi tên sẽ bấm trên Lớp 1, không gửi click thật cho tới khi tự tắt Dry-Run). `Auto-position` và `Auto-item` chạy ở chế độ an toàn `preview_only` (chỉ vẽ mũi tên chỉ hướng trên Lớp 1 vì chưa có OCR từng ô ghế/khay đồ).
  - An toàn vận hành: nút **`⛔ DỪNG KHẨN (ESC)`** luôn thấy + phím `ESC` động (chỉ đăng ký khi Auto đang BẬT, không chặn menu ESC của game lúc Auto TẮT) + tự hủy hàng đợi khi phát hiện di chuột tay (`> 24 px`) + kiểm tra TFT foreground & khớp `state_hash` trước/sau đếm ngược + trễ & lệch tọa độ ngẫu nhiên + giới hạn vòng + log kiểm toán đầy đủ (**0 `OpenProcess`**, dùng chuẩn Win32 `SendInput` 40-byte `INPUT` x64).
  - **Giới hạn OS/Vanguard đã kiểm chứng thực tế trên máy thật (13/12/2026):** khi Riot Vanguard (`vgk.sys`) / TFT đang chạy, Win32 chuẩn `SendInput(INPUT_MOUSE)` bị hệ điều hành/Vanguard từ chối với mã lỗi **`ERROR_INVALID_PARAMETER (87)`** (`backend_blocked_err87`); Coach **không** cố vượt rào Vanguard (không cài driver kernel/interception), chỉ ghi rõ lỗi `err=87` lên trạng thái/log và giữ chỉ báo viền sáng + mũi tên trên Lớp 1.
- **Đóng gói zip v1.6.0:** loại trừ `.venv/`, `llama/`, model `.gguf`, `data/cache/`, `data/templates/`, `.coach.lock`, `debug_crops/`, `*.log`, `SESSION_REPORT_*.txt`, `config_regions.json`, `overlay_layout.json`, ảnh trận thật. Kiểm chứng giải nén sạch: **201/201 PASS** (`--offline`) + `--demo` exit 0.
  - Bản phát hành `tft-vn-coach-v1.6.0.zip` (26 file, `347,076 bytes`): `MD5 = 3e363efe6f7d972db9f126f42fc578cc` (`SHA-256 = bb271d340823d118e8e52624897f947f821d5b9f0021e260a6a31f784e29afbd`) · Test từ bản giải nén sạch: **200/200 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.6.0.md5.txt`.)*

## Thay đổi ở v1.5.1 (vá Đợt 1 + Đợt 2 + Mục 7 + tắt app/tự tắt theo game, 13/12/2026)

- **1.1 Khóa OCR chung & đồng bộ F9 (`V15LiveSession`, `watcher.py`):** một `threading.Lock` chung bảo vệ trọn luồng `grab → OCR → rule → overlay` giữa Settle-Window watcher, F9 và F8 (tối đa 1 luồng OCR chạy tại một thời điểm). F9 đi qua `watcher.force_refresh()` để đồng bộ trạng thái hash + `last_ocr_ts`, không kích hoạt lặp cùng khung hình.
- **1.2 Gỡ hoàn toàn `OpenProcess` khỏi mã nguồn chạy thật (`capture.py`):** nhận diện cửa sổ TFT thuần qua Win32 `EnumWindows` + `GetWindowTextW` + `GetClassNameW` (`'TFT  '` / `'UnrealWindow'` / `'RiotWindowClass'`, loại `Chrome_WidgetWin_1`) — đã kiểm chứng trực tiếp khi Vanguard đang chạy. Tầng logic thuần dùng `ntpath.basename` chuẩn hóa cả `\` và `/` để test pass trên mọi hệ điều hành.
- **1.3 Tối ưu Watcher giảm CPU & loại nhiễu giao tranh (`watcher.py`):**
  - Dải lõi `AUGMENT_TEXT_BAND` (`y=528..564`) **chỉ** đưa vào chữ ký watcher ở vòng `2-1`, `3-2`, `4-2` khi chưa chọn xong lõi (ngoài 3 vòng này loại bỏ VFX giao tranh 3D giữa bàn → **0 lần trigger OCR trong 25 s giao tranh**).
  - Mỗi tick **200 ms** chỉ chụp **2 ROI nhỏ** (`shop` + `stage`, qua `MssRoiGrabber`), chỉ chụp khung hình 1920×1080 đầy đủ sau khi settle 2 frame + qua cooldown 0,5 s. Đồng bộ lại chữ ký khi chuyển vào/ra vòng lõi tránh OCR lặp.
  - **Số đo thật trên PC Windows (8 nhân logic, đã bật Mục 7.2 `aHash` từng ô):** 1 tick poll ROI nhỏ TB **33,35 ms** (`30,72–36,50 ms`); CPU tiến trình khi idle 30 s **0,000%**; CPU khi giao tranh 25 s (poll 200 ms thật) **0,555%** (đạt ngưỡng `<2%`; đo live trận thật ổn định **0,12%**, chuyển vòng + OCR lõi 51,3 s **1,558%**).
- **1.4 Sanity trước state, chặn HP 1–100 & trung thực khi không đọc được vàng (`main.py`, `coach.py`):**
  - `sanity_check_snapshot` chạy **trước** khi dựng state dict, `evaluate_pivot_warnings` và `state_hash`; HP ngoài `[1, 100]` bị loại thành `None` (không kích hoạt nhầm `HP ≤ 35` / pivot).
  - Khi `gold_known = False`: dòng 1 ghi trung thực `(? vàng)` và **không** hô khẳng định `"bắt ô ..."`.
  - Sửa nhánh `elif` trong `evaluate_shop_tags`: ô `THUỘC BÀI` vừa mở thêm hệ vừa thiếu vàng nay hiện đủ cả `+Hệ` lẫn `(thiếu Xv)`.
- **2.1 Màn chọn lõi 2 tầng — xóa chọn mù (`coach.py`, `overlay.py`):**
  - Đã xóa logic `choose_augment` chọn mù ô nhận diện đầu tiên.
  - **Tầng 1 (có bằng chứng khớp bài):** gắn `★ Hợp bài` chỉ khi lõi khớp `top_augments` của comp đã pin/Top 3, có tier `S`/`A` riêng trong `comp_augment_tiers`, hoặc là Ấn/Vương Miện/Vòng Tròn/Huy Hiệu/Trái Tim trùng tộc/hệ chủ lực của comp đã pin (không khớp giả `Cursed Crown` / `Heart of Steel`).
  - **Tầng 2 (không khớp & chưa có cache tier):** `pick = None`, hiện đủ 3 tên lõi + bậc thật (`Bạc / Vàng / Kim Cương`), ghi `(chưa có dữ liệu tier S/A/B/C)` + nhắc `Bấm F8 hỏi LLM chọn lõi` (không xếp hạng theo bậc hiếm).
- **2.2 Hai chỉ số độ trễ trung thực (đo thật trên PC Windows, 15 khung trận thật, N=14 chuyển cảnh gồm 2-1/3-2/4-2):**
  - **Nội bộ `OCR+rule` (đường nóng F9):** TB **~0,44 s** (`323,6–590,8 ms`).
  - **Đầu-cuối tự động (Settle-Window 200 ms × 2 frame + chụp `mss` ROI/full + OCR+rule + cập nhật `QLabel`):** TB **~0,87 s** (`0,68–1,05 s`; nếu tính từ lúc bấm `D` trong trận thật, cộng thêm ~0,30–0,45 s animation trượt shop của game → cảm nhận khoảng **1,17–1,32 s**).
- **2.3 Test offline thiếu cache & chuẩn hóa mẫu số (`tests/test_all.py`):** chạy `tests/test_all.py --offline` trên bản giải nén sạch chưa `--sync` sẽ in thông báo rõ ràng chạy `python main.py --sync` trước và thoát êm mã 1 (không traceback). Toàn bộ test dùng chung mẫu số `[1/191]`…`[191/191]`; `[167]`/`[180]` được ghi chú rõ là wiring-check.
- **2.4 Dời cảnh báo pivot thiếu Ấn sang sau `4-2` & làm rõ tài liệu (`coach.py`, `main.py --help`):**
  - Ở vòng `3-2`→`4-2` chỉ hiện ghi chú nhẹ `"Ghi chú: cần <Ấn> ở 4-2"` (không gắn `"CẢNH BÁO PIVOT:"` để tránh bỏ pin oan trước lõi `4-2`); sau `4-2` (`4-3+`) mới cảnh báo pivot nếu chưa đạt mốc hệ theo đúng dữ liệu MetaTFT `comp_trait_counts` (đã bỏ ngưỡng tự đặt `max(3, ...)`).
  - **Phím `F8` có 2 nghĩa theo chế độ:** trong chế độ **overlay mặc định**, `F8` = hỏi LLM cục bộ theo yêu cầu; trong chế độ **`--capture`**, `F8` = chụp tay 1 khung hình (ghi rõ trong `python main.py --help`).
  - **Dòng 3 overlay ghi `"khung:"`** thay cho `"thiếu:"` là quyết định trung thực vì coach chưa đọc bàn đấu/ghế chờ 3D, nên không khẳng định tướng nào bạn đang thiếu trên sân.
  - Cờ `--classic` (gọi LLM trên đường nóng v1.4) và `--allow-remote-server` là ngoại lệ opt-in có chủ đích, mặc định TẮT.
- **7.1 Tier lõi thật từ MetaTFT (`augments_tiers` + `comp_augment_tiers`) & matcher tên lõi tiếng Việt (`metatft.py`, `vision.py`, `coach.py`, `overlay.py`):**
  - Sync thêm 2 endpoint chính thức của MetaTFT ở lúc `--sync`/startup (không bao giờ gọi mạng khi đang chơi): `api-hc.metatft.com/tft-stat-api/augments_tiers` (**361 lõi Set 19**, bậc `S/A/B/C/D`, curated `META Spencer`) và `api-hc.metatft.com/tft-comps-api/comp_augment_tiers` (**32 đội hình** có tier lõi riêng), lưu cache `set19_augments_tiers.json` & `set19_comp_augment_tiers.json`, ghép thẳng vào tên lõi tiếng Việt qua `apiName`.
  - Nâng cấp `fuzzy_match_augment()` (tham khảo `noahacgn_hexlens` & `hungp1601_TFT-Companion`): chuẩn hóa số La Mã OCR đọc nhầm (`11→II`, `111→III`, `Ⅰ/Ⅱ/Ⅲ`), giữ phân biệt `+`/`++`, ưu tiên tiền tố Set 19 (`DA_* > TFT19_*`), và chấm điểm exact → prefix → substring → Jaro-Winkler.
- **7.2 `aHash` từng ô shop cho Settle-Window (`watcher.py`):**
  - Port `ahash_64()` + `[u64; 5]` theo 5 ô thẻ shop (tham khảo `iWorkers_TFT_auto_pick`): tính khoảng cách Hamming **tối đa theo từng ô** (ngưỡng `≥ 6` bit) thay vì gộp chung cả dải shop → phát hiện ngay cả khi người chơi chỉ mua **1 lá duy nhất** (4 lá kia đứng yên: khoảng cách thực đo = `26`, đứng yên kể cả 4 lá phát sáng cặp = `0`, roll đổi vòng = `23`), vẫn chỉ tốn 2 lần `mss.grab()`/tick.
- **Tắt ứng dụng thuận tiện & tự đóng khi tắt game TFT (`overlay.py`, `capture.py`, `watcher.py`, `main.py`):**
  - Thêm 4 cách tắt gọn: phím tắt toàn cục **`Shift+F10`**, nút đỏ **`✕ Tắt Coach`** tự hiện khi bấm **`F10`** mở khóa kéo, menu chuột phải trên biểu tượng khay hệ thống (**`QSystemTrayIcon`**), và **`GameExitMonitor`** tự đóng Coach khi game TFT tắt hẳn (kiểm tra 3 lượt liên tiếp qua Win32 `EnumWindows`, 0 `OpenProcess`; truyền `--no-auto-exit` nếu muốn tắt tính năng tự đóng).
- **Vá nóng từ kiểm chứng realtime trận thật (3 lượt live tài khoản phụ, 13/12/2026):**
  - Màn chọn lõi `2-1`/`3-2`/`4-2`: giữ hiển thị màn lõi 2 tầng khi người chơi reroll lõi hoặc nền 3D đổi pixel trong lúc `shop=[]` (không bị ghi đè thành `"chưa thấy shop (0/5)"`).
  - `detect_player_hp_rect()` (`vision.py`): siết bộ lọc viền vàng ánh kim (`B ≤ 72`, `R − B ≥ 75`) để miễn nhiễm sàn đấu cát/vàng sáng quanh bảng điểm (đọc đúng HP **12/12** trên cả sàn tối lẫn sàn cát sáng).
  - `is_stage2_phase()` (`coach.py`): mở rộng hạ gắt `BỎ` → `GIỮ MÁU?` cho cả **Stage 1 (`1-2`→`1-4`)** đến `3-1` để không gắn `BỎ ★CẶP` cho cặp đầu trận.
  - `match_top_comps()` (`metatft.py`): cân bằng điểm tộc/hệ kích hoạt (`cnt ≥ 2`) với Avg Placement để 1 tộc/hệ chưa kích đầu trận (`1/2`) không đẩy bài yếu (`Avg 5.28`) lên trên bài mạnh (`Avg 4.22`).
  - `resolve_trait_name()` (`metatft.py`): sửa lỗi OCR đọc nhầm dấu tiếng Việt `ô/ồ/ổ` thành `6` (`'D6Te' → 'Slayer' / Đồ Tể`, `'C6 Die' → 'Classical'`, vẫn giữ nguyên `'8-Bit'`), đọc đủ **6/6** tộc/hệ.
  - Bỏ qua OCR `augment_1..3` ở `2-1`/`3-2`/`4-2` khi `detect_shop_ui(frame)` bật (`skip_augments=True`, `vision.py`/`main.py`) → tiết kiệm ~100–150 ms và loại sạch rác `raw_log` sau khi đã chọn lõi xong.
  - Cache cột Tộc/Hệ trái theo **mặt nạ chữ sáng (`gray ≥ 140`) từng hàng** (`vision.py` `_read_traits`): bỏ qua nhiễu nền bán trong suốt (nước/lá động sau bảng Tộc/Hệ) → tăng tốc pha roll 9 tộc/hệ Stage 3 từ **`0,67–0,77 s` xuống còn `0,30–0,32 s`** (**nhanh hơn 2,2×**, trait OCR từ `~350 ms` → `~1 ms` khi tộc/hệ không đổi).
- **Đóng gói zip v1.5.1:** loại trừ `.venv/`, `llama/`, model `.gguf`, `data/cache/`, `data/templates/`, `.coach.lock`, `debug_crops/`, `*.log`, `SESSION_REPORT_*.txt`, `config_regions.json`, ảnh trận thật. Sau khi giải nén sạch, chạy `python main.py --sync` một lần có mạng rồi chạy `python tests/test_all.py --offline` (**192/192 PASS**) và `python main.py --demo` (exit 0).
  - Bản phát hành `tft-vn-coach-v1.5.1.zip` (23 file, `303,949 bytes`): `MD5 = b7a3a86d8ea575a06adaf9546a409bc7` (`SHA-256 = 83d5f138452fca8aee05076df7c0ab41a2091f45bc4e891913fba6109a276fed`) · Test từ bản giải nén sạch: **192/192 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.5.1.md5.txt`.)*

## Thay đổi ở v1.5.0 (liếc 5 giây — quyết định dưới 0,5s nội bộ)

- **Overlay 4 dòng cố định (`format_v15_overlay`):**
  1. **Phán quyết 1 câu có số liệu** (`vòng · vàng · máu → việc quan trọng nhất`) + 1 call kinh tế duy nhất (`GIỮ VÀNG / LÊN CẤP / ROLL / ỔN ĐỊNH`). Câu chữ trung tính (`Shop không có bài — giữ vàng`, không nói "Ổn — giữ vàng"); **tắt chế độ im lặng khi máu ≤ 35**.
  2. **5 ô shop gắn nhãn vai trò trung thực:** `LÕI` / `THUỘC BÀI` (kèm `+Hệ` nếu hệ chưa kích) / `BỎ` (hạ gắt thành `GIỮ MÁU?` ở Stage 2: 2-1→3-1) + `★CẶP` **chỉ khi shop tự hiện ≥ 2 bản sao trùng nhau** + đóng dấu `(shop đọc X/5)`. Ở màn chọn lõi hiện bậc thật của MetaTFT (`Bạc / Vàng / Kim Cương` — **không bịa tier S/A/B/C** vì MetaTFT không cung cấp tier lõi theo comp).
  3. **Bài đã pin / gợi ý** + khung tướng chủ lực, hoặc **cảnh báo pivot có bằng chứng cứng** (4-1+ thiếu hệ chính, HP ≤ 30 bài Fast 8/9 thiếu cấp/vàng, 3-2+ bài cần Ấn chưa kích đủ mốc).
  4. **Món chuẩn carry tiếng Việt** từ dữ liệu MetaTFT (`builds` / `unit_bis_items`) + độ trễ thực.
- **Đưa LLM ra khỏi đường nóng:** cập nhật đường nóng chạy thuần rule tất định + MetaTFT (**TB 0,49s** đo trên 10 khung trận thật, rule chỉ ~1 ms), không chạy LLM nền bất đồng bộ đè kết quả cũ. Muốn hỏi LLM cục bộ: bấm **F8** (bắt buộc kiểm tra `state_hash` — shop/vòng đã đổi trong lúc LLM nghĩ thì hủy kết quả cũ). Giữ nguyên văn `SYSTEM_DECISION` và mọi plan đều qua validator.
- **Tự cập nhật Settle-Window (`tft_vn_coach/watcher.py`):** poll dHash mỗi 250 ms **chỉ khi cửa sổ TFT foreground** (`TFTClient-Win64-Shipping.exe` / `'TFT  '`), chờ 2 frame liên tiếp ổn định (`diff ≤ 2 bit`) để bỏ animation trượt shop, cooldown 0,5 s, cổng `detect_shop_or_augment_ui` (16/16 chính xác trên ảnh thật) bỏ vòng đi chợ/loading; **F9** ép cập nhật ngay bỏ qua cooldown. Dùng `--no-auto` để tắt tự cập nhật, hoặc `--classic` để dùng lại giao diện chi tiết v1.4.
- **Pin comp nhanh & ẩn comp cần Ấn (`CompPinManager`):** tự ẩn comp yêu cầu Ấn (≥50% tỉ lệ chơi) và Hero Augment khỏi Top 3 tự động; bấm **F7** xoay vòng `tự động → pin #1 → pin #2 → pin #3 → tự động` kèm 2 hướng phụ "khi nào nên chọn".
- **Phím tắt v1.5 (chế độ overlay):** `F9` ép cập nhật · `F7` xoay/pin Top 3 comp · `F8` hỏi LLM cục bộ theo yêu cầu *(lưu ý: trong `--capture`, `F8` là chụp tay)* · `F10` bật/tắt xuyên chuột & kéo vị trí · `Ctrl+Q` thoát.
- **Dòng 3 `"khung:"`:** ghi danh sách tướng chủ lực của đội hình (`khung: ...`) thay vì `"thiếu:"` vì ở bản live hiện tại coach chưa đọc bàn đấu/ghế chờ 3D.
- **Đóng gói zip v1.5.0:** loại trừ `.venv/`, `llama/`, model `.gguf`, `data/cache/`, `data/templates/`, `debug_crops/`, `*.log`, `SESSION_REPORT_*.txt`, `config_regions.json`, ảnh trận thật. Sau khi giải nén zip sạch, chạy `python main.py --sync` một lần có mạng để tải cache MetaTFT trước khi chạy `python tests/test_all.py --offline`.
  - Bản phát hành `tft-vn-coach-v1.5.0.zip` (23 file, `273,076 bytes`): `MD5 = 8baf054b623e36bca13602884af5f05d` · Test: **180/180 PASS** (`--offline`) + `--demo` exit 0. *(Ghi chú: dòng MD5 này ghi trên README bản máy làm việc sau khi đóng gói vì file zip không thể chứa MD5 của chính nó; file checksum đi kèm nằm ở `tft-vn-coach-v1.5.0.md5.txt`.)*

## Kiểm thử

```bash
python tests/test_all.py
# Hoặc chạy hoàn toàn offline (sau khi đã sync data/cache/):
python tests/test_all.py --offline
```

Tất cả check trong `tests/test_all.py` (vòng sửa 3: [57]–[75], vòng sửa 4: [76]–[95],
vòng sửa 5: [96]–[115], v1.3.2 auto-setup LLM: [116]–[126], v1.4 template/xuyên chuột/
telemetry: [127]–[134], v1.4.1/v1.4.2 capture: [135]–[150], rà soát & cứng hóa Windows/Phase 1:
[151]–[157], hiệu chỉnh trận thật Giai đoạn 0: [158]–[160], đọc cột Tộc/Hệ trái & khớp đội hình:
[161]–[164], triệt đồng xu vàng OCR & cứng hóa overlay PySide6: [165]–[167], v1.5.0 overlay 4 dòng, nhãn shop theo stage/HP, Settle-Window, pin Top 3 & ẩn comp cần Ấn:
[168]–[180], **v1.5.1 vá Đợt 1 & 2 (khóa OCR chung, gỡ OpenProcess, ROI nhỏ 200ms/dải lõi, sanity trước state/HP/vàng,
màn lõi 2 tầng, thoát êm offline thiếu cache, cảnh báo Ấn sau 4-2) + 3 vá realtime + Mục 7.1 tier lõi MetaTFT +
Mục 7.2 aHash từng ô shop + tắt app/tự tắt theo game + 7 vá realtime trận thật: [181]–[192], **v1.6.1 Lớp phủ hướng dẫn 3 lớp thuần chỉ đọc (Lớp 1 căn chuẩn 0px che khuất, Strip màu RGB, Hex 4×7 tooltip + lật gương, Item Queue BiS + thay thế, Odds/Pool, Layout persistence) + Vá LLM chọn lõi + Khóa 0 `SendInput`/0 `OpenProcess` + Vá `detect_shop_ui` roll miễn phí: [193]–[201]**, **v1.6.2 Poll burst thích ứng 65ms + xóa badge tức thì `on_shop_changing` + UI mượt 30 FPS + tab `Log AI` (Rule & Qwen3 LLM) + chuyển phím `F5`/`Shift+F5` + cache vision: [202]**, **v1.6.3 Vá realtime trận thật (chống nhiễm độc cache Sell Bar, giữ HP khi mở Champion Inspector, cache Tộc/Hệ `BOX` + auto contrast-stretch, Directive `short_gold`, HUD đầy đủ `advice_for_snapshot_v15`): [203]**, **v1.6.4 Tối ưu hiệu suất từ 40 repo mẫu (`TextRecognizer`-only + ORT `allow_spinning=0`, 1-SGEMM BLAS 9,5×, `InMemoryOcrMemo` + `same_pixels`, Variant-2 `preprocess_inverted_contrast`, `十→+` & Dice bigram lõi): [204]**, **v1.6.5 Sàn đấu 28 ô hex + Tự nhận diện túi trang bị Set 19 (`item_bench.py`, `detect_combat_phase`, badge `GHÉP TRƯỚC`/`★ ẤN BÀI`/`?`, hàng đợi đồ tự động, `on_select_pin`): [205]–[206]** — **tổng 206 checks**)
phải pass; `python main.py --demo` phải exit 0.

## Thay đổi ở v1.3 (so với v1.2)

- **Sửa indexing dữ liệu (P0):** tên đồ so khớp không phân biệt hoa/thường (bẫy `Tear of the Goddess`/`Tear Of The Goddess` làm gãy recipe, nhất là Blue Buff cần 2× Tear); Seraphine đúng trait `[Indie]` (ưu tiên entry `DA_*`, bỏ entry legacy `TFT19_`); Akali hợp 2 biến thể thành `[Freestyle, K/DA, True Damage]` (xấp xỉ có chủ ý, đã ghi chú); 5 tên lõi từng bị drop do trùng apiName (`Crit Rune`, `Feeling Lucky`, `Bundle o' Shrooms II`, `Gain 21 Gold`, `Gain 28 Gold`) nay index theo tên EN; 7 tên non-shop (nhạc cụ Baron, Golem, The Beast…) loại khỏi shop-matching; tên trait chuẩn hoá khi join (`BeachPop`/`Beach Pop`, `KDA`/`K/DA`, `RB`/`R&B`).
- **Validator chặt hơn (P0):** kiểm tra `in` (phải ở hàng chờ hoặc vừa mua), `out` (phải trên bàn), carry/`front` phải trên bàn SAU in/out, bàn sau in/out ≤ `board_max`, tối đa 3 đồ/tướng, roll cần ≥2v / level cần ≥4v; diagnostic riêng khi drop đồ (mảnh lẻ / Emblem / Radiant / đồ không rõ / đồ đã biết nhưng không ghép được); không còn lọc/coerce lặng lẽ — mọi lần bỏ đều có warning. Validator và fallback dùng chung một luật.
- **Thứ tự gợi ý + fallback (P0):** sell → buy → out → in → items → front → action (cả `advise_round` lẫn overlay); fallback nay field tướng vừa mua, gold-check từng lần mua, bỏ ngưỡng level `gold >= 50` (level chỉ sau khi bàn đã settle và còn ≥4v, khi bàn đã đầy); cap roll 3/vòng (quá thì downgrade về save); augment gate chỉ 2-1/3-2/4-2, 1 lần/stage, chỉ khi đọc đủ 3/3 tên và nhận diện đủ 3/3.
- **`regions_reference.json` + `--calibrate` (P0):** bảng đối chiếu tọa độ coach vs TFT-OCR-BOT, JinChanChanTool (current + legacy), montador-tft, ndh0408, GijungKim. **Shop của coach lệch ~69px sang trái so với template hiện tại của JinChanChanTool** (x 485/686/888/1089/1290 vs 553/755/957/1159/1361, y ~1040) trong khi gold khớp chính xác template hiện tại — đây là mục kiểm tra số 1 khi `--calibrate` trên máy thật. Không tự đè tọa độ coach bằng số tham khảo.
- **OCR (P0):** grayscale + OTSU (tự cài bằng numpy, không thêm dependency) + upscale 3×, bật mặc định cho vùng số + tên shop, tắt được qua flag `preprocess` của `ScreenVisionReader`; lọc số ở tầng post-OCR (RapidOCR **không có** whitelist API — đã verify với wheel 1.4.4, đừng đi tìm nữa); 5 ô shop OCR song song (ThreadPoolExecutor, 1 screenshot); dHash keyframe — shop không đổi thì dùng lại kết quả OCR trước.
- **Endpoint `comp_details` (P1):** `GET /tft-comps-api/comp_details?comp={clusterId}&cluster_id={3 chữ số đầu}` — đã verify live (trả 200, có `results.positioning.units[].positions[]` với cell 1–28; cell 1–7 là hàng sau, 22–28 là hàng trước). Frontline = tướng có cell hay gặp nhất ngoài hàng sau; dùng để điền `front` của fallback và validate `front` của LLM. `unit_detail` (days=3) chỉ fetch thử, chưa nối vào BiS (xem ghi chú trong `metatft.py`).
- **Evidence line (P1):** mọi gợi ý (overlay + demo) kèm dòng nguồn, vd. "63 đội hình · patch 19.1c · 1.234.567 ván (MetaTFT, 1 ngày)".
- **Cache theo patch (P1):** patch đã resolve được lưu cạnh cache; nếu patch đổi, refetch comps/meta dù còn trong TTL (meta 24h, lookup 12h).
- **Hotkey Win32 (P1):** F9 qua `RegisterHotKey` + `QAbstractNativeEventFilter` bắt `WM_HOTKEY` trên Windows, fallback lặng về gói `keyboard` khi không phải Windows hoặc đăng ký thất bại.
- **Calibration UX (P1):** augment rect về 32px (từ 36px); region ≤10×10 coi là "chưa cấu hình" và bỏ qua kèm log; debug crop lưu 1× (giữ cap 50 file); augment "đọc được nhưng không nhận diện" được flag trong raw_log thay vì drop lặng.
- **LCU (P1):** KHÔNG đọc live `:2999` ở v1.3. LCU chỉ là ý tưởng phát hiện hết trận (pattern bdprk), chưa cài đặt; cần 1 lần poll live trên máy thật trước khi dùng `:2999` cho bất cứ thứ gì (bằng chứng mâu thuẫn: code TFT-OCR-BOT 2024 đọc level/HP từ `:2999`, nhưng probe ndh0408 nói gold trả số vô nghĩa/không có HP, còn GijungKim FINDINGS.md nói client TFT standalone không có cổng `:2999`).
- **Dữ liệu Set 19 (P1, cập nhật v1.3.1 — Q12 verify live 12/12/2026):** CommunityDragon cho Set 19 là **chưa chứng minh được**: Team Planner chắc chắn không có Set 19 (chỉ tới TFTSet18); file TFT chính `cdragon/tft/en_us.json` (23,1 MB) có tồn tại nhưng không đọc được nội dung qua text fetch. **Riot Data Dragon 16.24.1 đã verify live có Set 19** — đó là nguồn chuẩn. Coach dùng endpoint live MetaTFT + Data Dragon/tftkit làm validation; **không bundle dữ liệu TFT_DDragon** (repo không có license; README của nó liệt kê patch tới 18.7, chưa có 19.x).

## Giới hạn bản v1.3 (đọc kỹ trước khi dùng trong trận)

- **Chế độ live chưa đọc được bàn/bench/đồ chờ:** coach OCR shop, số HUD (vàng/cấp/XP/máu/vòng) và màn chọn lõi; v1.4 thêm đối chiếu template thẻ shop (chưa hiệu chỉnh tọa độ, xem mục v1.4.0) nhưng ghế chờ là mô hình 3D nên vẫn chưa đọc được. Trong trận, đội hình gợi ý mặc định theo đội meta mạnh nhất hiện tại (chưa "nhìn" được đội bạn đang chơi), tính năng live mạnh nhất là **mua gì trong shop + chọn lõi nào**. Muốn gợi ý theo đúng đội đang chơi thì cần đọc bàn bằng template matching (chưa có ở v1.3) — đó là bước phát triển tiếp theo, không phải lỗi.
- **Tọa độ là ước lượng 1920×1080:** lần đầu chạy phải `--calibrate` trên đúng máy và chỉnh `config_regions.json` cho khớp. Đặc biệt: shop có thể lệch ~69px so với template hiện tại (xem `regions_reference.json`).
- **Dữ liệu MetaTFT cần mạng** lần đầu (sau đó cache 12 giờ lookup / 24 giờ meta, hết mạng vẫn dùng cache cũ; patch đổi thì refetch).
  Không có endpoint player nên không có cache "player 15 min". Validation Data Dragon/tftkit
  là kiểm tra offline lúc phát hành, không chạy trong code lúc chơi.
  Lưu ý: TTL tính theo thời gian sửa file (mtime) trong cache — giải nén lại zip bằng tool không
  giữ mtime có thể làm cache trông như mới/cũ hơn thực tế; nếu nghi cache đã cũ thì chạy
  `python main.py --sync` một lần để tải mới.
- **Mở coach chậm tới ~2–2,5 phút trên mạng 4G xấu:** đó thường là `store.sync()` chờ timeout khi tải dữ liệu MetaTFT mới
  (4 dataset × 15 s; nếu patch đổi thì 4 dataset đó bị tải lại thêm một lượt nữa → tối đa ~120 s);
  hết timeout sẽ tự dùng cache cũ rồi mở overlay — cứ đợi, không cần tắt.
  (Prefetch `comp_details` sau đó cũng có thể chờ thêm tới ~24 s trên mạng treo: 15 đội / 5 worker × timeout 8 s.)
- **Mạng lúc chạy:** chỉ có sync MetaTFT (lúc mở/`--sync`) và llama-server localhost. Model OCR đi kèm gói pip
  `rapidocr-onnxruntime` 1.4.4 (xem mục "Sử dụng" bước 4), không tải thêm từ mạng lúc chạy — không có host
  tải model OCR nào khác.
- **Hotkey:** F9 qua Win32 `RegisterHotKey` trên Windows (PySide6); nếu PySide6 hỏng thì fallback
  Tkinter — **v1.3.1: Tk cũng dùng `RegisterHotKey` toàn cục trong thread riêng** (đẩy sự kiện
  vào mainloop qua `event_generate`), nên F9 hoạt động cả khi game đang focus; chỉ khi Win32
  đăng ký thất bại mới về binding cửa sổ cũ (chỉ kích hoạt khi overlay focus). Game phải chạy **Borderless**,
  không phải Exclusive Fullscreen.
- **Hai bản sao cùng tướng chia chung ngân sách 3 đồ (giới hạn đã biết):** validator gộp đồ theo tên
  tướng nên hai bản sao của cùng một tướng (vd. hai Galio cầm 2+1 đồ) bị tính chung là đã đủ 3 đồ —
  đồ thứ 3 có thể bị từ chối dù từng bản vẫn còn ô trống. Đây là giới hạn của việc đồ được key theo
  tên tướng (các bản sao không phân biệt được), không phải lỗi tính toán; hướng fail-safe (không bao
  giờ gợi ý plan không làm được).
- **Chế độ LLM cần `llama-server` chạy local** với model `tft-qwen3-0.6b-q8_0.gguf` ở `127.0.0.1:8080`; chưa bật thì tự lùi về gợi ý MetaTFT.
- **LCU `:2999` chưa dùng:** chưa có lần poll live nào trên máy thật chứng minh cổng này trả số liệu đúng trên client VN (xem mục LCU ở trên).
- **Chỉ là trợ lý gợi ý, không tự chơi:** tool không bấm chuột, không đọc bộ nhớ game. Bạn vẫn tự chơi hoàn toàn; rủi ro bị Riot phạt thấp hơn nhiều so với bot tự chơi, nhưng không phải bằng 0 — **chỉ dùng trên tài khoản phụ, không bao giờ dùng tài khoản chính** (xem cảnh báo ở đầu README).

## Dự định tiếp theo (chưa làm)

- **Đọc bàn/bench/đồ chờ:** template matching icon **không** đọc được ghế chờ (mô hình 3D — phản biện Gemini 12/12/2026); hướng còn lại là cột Tộc/Hệ + khay đồ (2D cố định) trước, bench 3D là nghiên cứu riêng (ONNX/YOLO chỉ khi CPU cho phép). Shop-diff suy luận bàn/ghế từ lịch sử mua/bán bị trôi trạng thái, chỉ làm tín hiệu phụ.
- **Drag-to-draw region calibration UI** (pattern JinChanChanTool `FastSettingPositionService`): kéo chuột vẽ trực tiếp vùng cần đọc trên overlay trong suốt, lưu vào `config_regions.json`. Chỉ để vẽ vùng đọc lúc căn chỉnh — không bao giờ bấm vào game. Chưa làm ở v1.3 vì quá lớn và cần máy thật để verify.
- LCU `:2999` làm nguồn phụ (chỉ sau khi poll live chứng minh đúng; không bao giờ dùng gold từ `:2999`).
- `unit_detail` (days=3) nối vào tín hiệu BiS nếu chứng minh được nó cải thiện `suggest_craftable_bis`.
- Carry-lock qua các vòng (model hay tự mâu thuẫn: đổi carry, bán tướng vừa mua).

## Thay đổi so với bản gốc trong zip (build 11/12/2026)

- `metatft.py`: User-Agent đổi từ mạo danh Google-Agent sang UA thật của tool (endpoint MetaTFT chấp nhận UA thường, đã kiểm chứng).
- `coach.py` (v1.2, lịch sử — đã sửa lại ở v1.3.1): bản v1.2 từng đổi system prompt thành
  "coach chỉ gợi ý, không điều khiển tool tự chơi"; **v1.3.1 đã khôi phục SYSTEM_DECISION về
  đúng chuỗi đã train của LLM_TFT** (xem mục "Thay đổi ở v1.3.1", Q1 — wording "điều khiển
  tool tự chơi" chỉ là format đã train, coach vẫn 100% read-only). Phần còn hiệu lực:
  action lạ/missing mặc định về `save`.
- `overlay.py`: cửa sổ PySide6 tự co giãn theo nội dung gợi ý thay vì cố định 440×220.
- Thêm `run.bat` để chạy nhanh trên Windows.

## Hạn chế kỹ thuật hiện tại (v1.6.5)
- Chỉ hiệu chuẩn 1920×1080 Borderless client VN; DPI/skin sàn khác có thể lệch tọa độ, nhất là lớp hex.
- OCR có thể đọc sai; trường không chắc hiện `?`. Bàn 3D và đồ đã gắn trên tướng chưa đọc được.
- Contested chỉ đáng tin khi đã scout kèm dấu thời gian.
- Tải llama-server chưa kiểm hash; chưa log cấu trúc/watchdog chuẩn nhà máy.
- Model LLM 639.447.008 byte không nằm trong repo (giới hạn file GitHub): tải theo mục Cài đặt hoặc Drive https://drive.google.com/file/d/1hZLvtCaca-LWDrFlGi8ttO8HB1cCnWZL/view, SHA-256 `3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1`.

## Hướng phát triển tương lai
Chủ dự án chốt 13/12/2026: read-only, bỏ AUTO vì rủi ro HWID Vanguard. Đóng băng tính năng, chuẩn hóa vận hành: v1.6.6 cầm máu (ThreadPool dùng chung, SHA-256 llama-server, build_release tự checksum, mặc định an toàn), v1.6.7 log JSONL + AppConfig + mổ hàm UI + cắt Log AI/drawer/Tk, v1.6.8 watchdog/fail-safe/soak 6 giờ + hộp đen diag, v1.6.9+ tính năng người dùng. Chi tiết trong `docs/`.
