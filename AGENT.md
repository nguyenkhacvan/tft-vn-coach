# AGENT.md — TFT VN Coach

> Tài liệu bàn giao cho các công cụ AI (và người) phát triển/bảo trì TFT VN Coach.
> Đọc file này + `README.md` (và xem chi tiết log/số đo máy thật trong `SESSION_REPORT_v1.5.1_20261213.txt` / `SESSION_REPORT_v1.5_20261213.txt` nếu có) trước khi sửa bất cứ thứ gì.
> Phiên bản hiện tại: **v1.6.5** (cập nhật 13/12/2026). Test: **206/206 PASS** (`--offline`) + `--demo` exit 0. **100% chỉ đọc màn hình (Read-Only thuần — 0 `SendInput`, 0 `OpenProcess` trên toàn bộ mã nguồn).** Nâng cấp theo bổ sung 13/12/2026 & mẫu duyệt `MAU-LOP-PHU-TFT.html`: (1) **Lớp vẽ đè sàn đấu 28 ô hex (4×7)** hiệu chuẩn phối cảnh 3D trực tiếp trên ảnh trận thật VN 1920×1080 (`live_02_164111_s3_5.png`, sai số ±0,5 px), vẽ phủ full toàn bộ 28 ô hex (4×7) bằng vòng lục giác rỗng (`QRegion` outer − inner) + hiển thị đủ toàn bộ 7–9 tướng của đội hình theo đúng tọa độ `cell_1..cell_28` từ MetaTFT `comp_details` (`★Carry` / `ĐẶT Tank` / tướng tuyến giữa-sau, hỗ trợ `⇄ Lật gương`, xuyên chuột & `WDA_EXCLUDEFROMCAPTURE=True`, **tự ẩn khi giao tranh / vòng đi chợ X-4 / chọn lõi** nhờ `detect_combat_phase()` 3 tín hiệu đạt 56/56 trên ảnh thật + live polling 1,5 s, bật/tắt độc lập trong `overlay_layout.json`); (2) **Nhận diện tự động túi trang bị 10 ô bên trái (`tft_vn_coach/item_bench.py`)** port bộ khớp 3 đặc trưng từ `zhansan379/jcc_s18` (`0,42` NCC xám + `0,30` histogram HSV + `0,28` khối 3×3, ngưỡng `0,55`), hiệu chuẩn riêng lưới VN 1920×1080 (`x0=13, y0=261, w=38, h=38, pitch=54`), đồng bộ 171 icon Set 19 từ Data Dragon `16.24.1` (`data/templates/item_icons.npz`, 830 KB), nhận diện huy hiệu số stack vàng (`has_stack_badge`), báo trung thực `?` khi không đọc chắc — **đo thật 60/60 ô (27/27 món + 33/33 ô trống = 100,0%) trên 6 khung trận thật VN (gồm cả màn chọn lõi bị làm tối)**, `6–10 ms` lúc đổi / **`0,87 ms`** khi không đổi; (3) **Badge túi đồ neo Lớp 1 (`GHÉP TRƯỚC → Carry`, `GẮN Carry`, `★ ẤN BÀI`, `?` nét đứt)** + **dòng tóm tắt Hàng đợi đồ & Contested gọn trên Lớp 2** + tự nạp mảnh thực vào `waiting_items` cho cả `Đồ` tab lẫn F8 Qwen3 LLM; (4) Vá lỗi `V15LiveSession.on_select_pin` (`pin_comp_id`) & `build_item_bench_badges` (`core_traits`). Giữ nguyên toàn bộ tối ưu v1.6.4 (1-SGEMM 9,5×, `TextRecognizer`-only, `OcrMemo`), 5 vá v1.6.3, Lớp phủ 3 lớp 30 FPS + `Log AI` + 6 phím Win32 `F9/F8/F7/F6/F5/Shift+F5`.
> Đồng tác giả: NyX (bản nháp) + Gemini (review 12/12/2026, chat "Review AGENT.md TFT").

## 1. Dự án là gì

Trợ lý AI **chỉ đọc màn hình** (read-only overlay) cho Đấu Trường Chân Lý bản
Việt Nam, 1920×1080 Borderless. Kết hợp:

- **MetaTFT** (dữ liệu meta trực tiếp: đội hình, trang bị BiS, bảng tra cứu
  tiếng Việt/Anh Set 19),
- **LLM_TFT** cục bộ (Qwen3-0.6B qua `llama-server`, chạy trên máy người dùng),
- **OCR màn hình** (RapidOCR) đọc shop/vàng/cấp/máu/vòng/lõi.

Người dùng bấm **F9** → coach đọc màn hình → hiện gợi ý bằng chữ trên overlay.
Coach **chỉ gợi ý**; người chơi tự thao tác.

Không có model/`llama-server` vẫn chạy được: tự lùi về gợi ý trực tiếp từ MetaTFT.

## 2. Luật cứng (không được phá, kể cả khi được yêu cầu "tiện tay")

1. **Chỉ đọc màn hình 100% (Read-Only thuần) — Không input-injection, không mở handle tiến trình game.** Tuyệt đối **không gọi `SendInput`, `mouse_event`, `keybd_event`, `pyautogui`, `OpenProcess`, `ReadProcessMemory`, `WriteProcessMemory`** ở bất kỳ file runtime nào (đã khóa cứng bằng test `[199]` và Gate 1). Nhận diện cửa sổ TFT và theo dõi game tắt thuần bằng Win32 `EnumWindows` + `GetWindowTextW` + `GetClassNameW` (`'TFT  '` + `'UnrealWindow'`). *(Ghi chú lịch sử: mô-đun Auto thử nghiệm ở v1.6.0 đã bị gỡ bỏ hoàn toàn ở v1.6.1 theo chốt của Nguyễn 13/12/2026 sau khi thực nghiệm chứng minh Riot Vanguard chặn `SendInput(INPUT_MOUSE)` với mã lỗi 87 — Coach quay về 100% read-only hướng dẫn trực quan an toàn nhất.)*
2. **Chỉ test tài khoản phụ**, không bao giờ tài khoản chính (rủi ro ban Riot,
   dù overlay đọc màn hình rủi ro thấp hơn bot tự chơi rất nhiều).
3. **`SYSTEM_DECISION` giữ nguyên văn** chuỗi đã train:
   `Bạn là huấn luyện viên TFT Set 19 cấp Thách Đấu, điều khiển tool tự chơi. Đọc trạng thái và chỉ trả lời đúng một object JSON theo yêu cầu.`
   Nghe như prompt của bot tự chơi nhưng đó là chuỗi model được train cùng —
   sửa chữ làm giảm chất lượng output. Muốn thử bản viết lại thì dùng A-B
   harness (`tft_vn_coach/ab_test.py`, 60 seed state), đo **raw-plan validity
   trước khi validator sửa**, có số liệu mới được đổi.
4. **Đường nóng v1.5 (tất định <0,5s) & thứ tự gợi ý chi tiết:**
   - Trên đường nóng live v1.5 (`advise_v15_fast` + `format_v15_overlay`), overlay
     hiển thị **4 dòng cố định** (Phán quyết / 5 ô shop `LÕI · THUỘC BÀI · BỎ · GIỮ MÁU?`
     + đóng dấu `shop đọc X/5` / Bài đã pin — dòng 3 ghi `"khung:"` thay vì `"thiếu:"`
     vì coach chưa đọc bàn/ghế 3D / Món chuẩn carry tiếng Việt), **không gọi LLM**
     và **không chạy LLM bất đồng bộ đè kết quả cũ**.
   - **Tách rõ 2 chỉ số độ trễ (đo thật trên PC Windows, v1.5.1, N=14 chuyển cảnh thật gồm 2-1/3-2/4-2):**
     - Nội bộ `OCR+rule` (đường nóng F9): **~0,44 s** (TB `439,6 ms`, min `323,6 ms`, max `590,8 ms`).
     - Đầu-cuối tự động (Settle-Window 200 ms × 2 frame + `mss` ROI/full + OCR+rule + Qt `QLabel`): **~0,87 s** (TB `865,2 ms`, min `678,4 ms`, max `1045,1 ms`; cộng thêm ~0,30–0,45 s animation trượt shop của game nếu tính từ lúc bấm `D`).
   - LLM chỉ chạy theo yêu cầu tường minh (**F8** ở chế độ overlay, hoặc màn chọn lõi khi bấm F8)
     và bắt buộc kiểm tra `state_hash` (`ask_llm_if_fresh`): shop/vòng đã đổi
     trong lúc LLM suy luận thì hủy kết quả cũ.
   - **Ngoại lệ opt-in có chủ đích (mặc định TẮT, Wave 2.4):**
     - `--classic`: chế độ giao diện chi tiết v1.4 gọi LLM trên đường nóng (chỉ chạy khi người dùng tự truyền cờ `--classic`).
     - `--allow-remote-server`: cho phép `--server` trỏ ngoài localhost (mặc định TẮT, chỉ bật khi tự chạy `llama-server` trên máy khác trong mạng nhà).
   - Ở nhánh chi tiết/LLM (`advise_round`, `--demo`, `--classic`, `format_advice_text`),
     thứ tự gợi ý cố định giữ nguyên: **sell → buy → out → in → items → front → action**;
     schema plan chuẩn: `PLAN_FIELDS` (`action, buy, sell, in, out, carry, items, front`);
     `action` chỉ nhận `save | level | roll`, giá trị lạ bị validator ép về `save`.
5. **Roll tối đa 3 lần/vòng** trong gợi ý (đếm theo số lần gợi ý, không phải
   số lần roll thật quan sát được). Bộ đếm khóa theo chuỗi vòng OCR đọc được
   (vd `"3-2"`): vòng đổi → đếm lại từ 0, các vòng cũ bị xóa khỏi bộ đếm.
   Hệ quả: OCR đọc sai vòng làm reset đếm — độ ổn định của OCR vòng là một
   phần của luật này, đừng "sửa" bằng timer.
6. **Lõi (augment — hiển thị 2 tầng + tier MetaTFT thật từ v1.5.1, bỏ chọn mù):** chỉ gợi ý chọn lõi ở vòng 2-1/3-2/4-2, một lần mỗi vòng.
   Nhận diện được đúng 2/3 lõi thì hiện 2 lõi đã biết kèm nhãn tin cậy thấp
   ("Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn
   hình"). Dưới 2/3: gợi ý vòng thường, không đoán tên. Một lần chọn
   partial 2/3 không chặn lần chọn full 3/3 sau đó trong cùng vòng.
   - **Tầng 1 (có bằng chứng khớp bài):** `evaluate_augments_v15` / `choose_augment` chỉ gắn `★ Hợp bài` (và trả về `pick = 1..3`) khi lõi khớp thật `top_augments_api` của comp đã pin/Top 3, hoặc có tier `S`/`A` riêng trong `comp_augment_tiers` của comp đó, hoặc là Ấn/Vương Miện/Vòng Tròn/Huy Hiệu/Trái Tim trùng tộc/hệ chủ lực của comp đã pin.
   - **Tầng 1b (có cache tier MetaTFT `augments_tiers` thật, không khớp riêng comp):** hiển thị nhãn tier thật `[S]`/`[A]`/`[B]`/`[C]`/`[D]` từ endpoint `api-hc.metatft.com/tft-stat-api/augments_tiers` (361 lõi Set 19, curated `META Spencer`, ghép vào tên tiếng Việt qua `apiName`) cạnh bậc hiếm (`Bạc/Vàng/Kim Cương`) và gợi ý ô tier cao nhất nếu rõ ràng (`S`/`A` không hòa) kèm nhắc `F8 hỏi LLM`.
   - **Tầng 2 (chưa có cache tier & không khớp bài):** `choose_augment` trả về `None` (**đã xóa logic chọn mù ô đầu tiên**); hiện đủ 3 tên lõi + bậc thật (`Bạc / Vàng / Kim Cương` — **không bịa tier**, không xếp hạng theo bậc hiếm) + ghi chú `(chưa có dữ liệu tier S/A/B/C)` + nhắc `Bấm F8 hỏi LLM chọn lõi`.
7. **Validator là lưới an toàn cuối & trung thực dữ liệu.** Mọi plan (gồm cả
   đường nóng v1.5 `advise_v15_fast`, nhánh fallback MetaTFT và nhánh LLM F8)
   phải qua `validate_and_enhance_plan` trước khi hiện: ngân sách vàng tích lũy
   (buy + level + roll ≤ vàng + tiền bán), bàn ≤ `board_max`, ≤3 đồ/tướng,
   roll ≥2g, level ≥4g, mô phỏng từng bước sell→buy→out→in→items→front→action.
   Nhãn shop tuyệt đối trung thực dữ liệu đọc được: không khẳng định cặp 2★
   trên ghế hay đồ trong khay; `★CẶP` chỉ gắn khi shop hiện ≥2 bản sao trùng
   nhau trong cùng khung hình; tắt chế độ im lặng khi `HP ≤ 35`.
8. **LLM chỉ nối localhost** (`127.0.0.1:8080`) trừ khi người dùng tự bật
   `--allow-remote-server`. `llm_setup` từ chối URL server không phải localhost.
9. **Gợi ý phải kèm bằng chứng:** patch, số đội hình, cỡ mẫu (vd "63 đội hình ·
   patch 19.1c · 1.214.855 ván (MetaTFT, 1 ngày)"). Không bịa số liệu meta.
10. **Tham khảo mã nguồn cục bộ (cập nhật 13/12/2026):** Dự án cá nhân, Nguyễn đã
    chốt bỏ qua ràng buộc giấy phép nội bộ và yêu cầu **BẮT BUỘC tra cứu cả 2 gói
    code tham khảo cạnh thư mục dự án** (`reference-repos/` [19 repo mới] và
    `reference-repos-cu/` [21 repo cũ]) trước khi tự viết tính năng mới; có sẵn code
    dùng được thì lấy/dịch/chỉnh từ đó trước và ghi rõ nguồn repo + file trong báo cáo
    phiên. Chỉ tự viết mới khi cả 2 gói đều không có.

## 3. Bản đồ code (v1.5.1, số dòng là ước lượng)

| File | ~Dòng | Trách nhiệm |
|---|---|---|
| `main.py` | ~1040 | CLI + `V15LiveSession` (khóa `ocr_lock` chung giữa Watcher/F9/F8, chạy `sanity_check_snapshot` trước state, `HP` 1–100), `--no-auto`, `--no-auto-exit` (tắt tự đóng khi game tắt), `--classic` (opt-in), `--allow-remote-server` (opt-in), `--sync` (gồm `sync_augment_tiers`)/`--calibrate`/`--capture`/`--demo`, `preflight_check`, `advice_for_snapshot_v15` |
| `tft_vn_coach/coach.py` | ~2060 | `HybridTFTCoach`: đường nóng tất định v1.5 (`advise_v15_fast`, `evaluate_shop_tags` kèm ghi chú kép `+Hệ` + `(thiếu Xv)`, `GIỮ MÁU?` vòng 1-2→3-1, vàng unknown `(? vàng)`, `evaluate_pivot_warnings` dời Ấn sau 4-2, `evaluate_augments_v15` gắn tier thật `[S/A/B/C/D]` + 2 tầng bỏ chọn mù, `CompPinManager`), `ask_llm_if_fresh` khóa `state_hash`, prompt, validator, roll cap, telemetry quỹ đạo vàng |
| `tft_vn_coach/watcher.py` | ~700 | v1.6.2 Settle-Window (`SettleWindowWatcher`: poll thích ứng `65 ms` khi shop đang roll/vừa đổi và `200 ms` khi đứng yên, chỉ grab 2 ROI nhỏ qua `MssRoiGrabber`, Mục 7.2 `aHash` từng ô shop `[u64; 5]` khoảng cách tối đa ≥ 6, bắn `on_shop_changing` ngay tick đầu roll để Lớp 1 ẩn badge cũ tức thì, settle 2 frame + cooldown `0,20 s`, khóa `ocr_lock` chung + đồng bộ F9; cổng `detect_shop_ui` hỗ trợ cả nút `"Đổi lại 0"` + `detect_augment_ui`) + `GameExitMonitor` tự đóng khi TFT tắt hẳn (3 lượt `EnumWindows`, 0 handle tiến trình) |
| `tft_vn_coach/metatft.py` | ~1510 | `MetaTFTStore`: tải/cache MetaTFT, prefetch `comp_details`, Mục 7.1 `sync_augment_tiers()` (`augments_tiers` 361 lõi S/A/B/C/D + `comp_augment_tiers` 32 comp, cache offline), `augment_tier_for()`, bảng tra cứu VI/EN (50 tộc/hệ + 159 trang bị VI + rarity lõi), `match_top_comps` (ẩn comp Ấn/HeroAugment mặc định), `when_to_pick_hint`, `MetaComp` |
| `tft_vn_coach/vision.py` | ~1960 | `ScreenVisionReader` v1.6.5: `TextRecognizer`-only + ORT `allow_spinning=0`, `InMemoryOcrMemo` + `same_pixels`, Variant-2 `preprocess_inverted_contrast`, `preprocess_gold_digits`, `detect_player_hp_rect`, khóa cache Sell Bar, `_read_traits` `BOX` 8×4, tích hợp **`ItemBenchLibrary`** (cache strip `46×536` `<0,9 ms` khi không đổi), **`detect_combat_phase()`** (`<0,8 ms` nhận diện giao tranh qua thanh tiến trình + bảng Sát thương để tự ẩn sàn 28 hex) |
| `tft_vn_coach/item_bench.py` | ~560 | `ItemBenchLibrary` v1.6.5 (mẫu `zhansan379/jcc_s18`, hiệu chuẩn VN 1920×1080 10 ô `x0=13, y0=261, 38×38, pitch=54`): sync 171 icon Set 19 Data Dragon → `data/templates/item_icons.npz`, phân biệt ô trống, nhận diện stack badge vàng (`has_stack_badge`), khớp 3 đặc trưng batch BLAS (`0,42` NCC + `0,30` HSV + `0,28` khối 3×3, ngưỡng `0,55`), báo trung thực `?` khi chưa chắc, tắt êm khi offline/thiếu cache |
| `tft_vn_coach/overlay.py` | ~1355 | Overlay tối giản v1.5 (`--simple-overlay` / `--classic`) + tiện ích Win32 `RegisterHotKey` (`TOGGLE_HOTKEY = QUIT_HOTKEY = "f5"`, `Shift+F5` thoát) & `WDA_EXCLUDEFROMCAPTURE` dùng chung + Tkinter fallback |
| `tft_vn_coach/overlay_state.py` | ~1450 | v1.6.5 view-model thuần Python: bảng Odds/Bể tướng Set 19 (`BrickComp`), sơ đồ Hex 4×7 + lật gương (`trungdq99`), **chiếu tọa độ sàn 28 ô hex 1920×1080 (`DEFAULT_ARENA_HEX_ROWS_1920x1080`, `build_arena_hex_overlays`, `is_carousel_stage`)**, **hợp nhất mảnh tự đọc + thủ công (`summarize_bench_items`, `build_item_bench_badges` → `GHÉP TRƯỚC`/`GẮN`/`★ ẤN BÀI`/`?`)**, hàng đợi ghép đồ BiS + đồ thay thế + dòng `quick_queue_line` gọn trên Lớp 2, Contested pool (`akkaz`), `build_ai_log_entry()`, lưu layout `overlay_layout.json` (`show_arena_hex`, `show_item_bench_badges`) |
| `tft_vn_coach/overlay_v16.py` | ~1940 | v1.6.5 Lớp phủ hướng dẫn 3 lớp PySide6 (100% chỉ đọc): Lớp 1 `AnchoredOverlayWindow` (`QRegion.setMask` diff-cache + `WDA_EXCLUDEFROMCAPTURE=True`, viền sáng 30 FPS, badge shop + lõi + **vòng lục giác rỗng 28 ô hex trên sàn đấu** + **badge túi đồ `GHÉP TRƯỚC`/`GẮN`/`★ ẤN BÀI`/`?`**), Lớp 2 `InteractiveCoachWindow` (6 HUD chip, Directive, Strip portrait màu RGB + Top-3, **dòng Hàng đợi đồ & Contested gọn**, 6 tab trong đó tab `Đồ` hiện mảnh tự đọc Set 19 + chip thêm tay), Lớp 3 Pill + công tắc **`Sàn đấu 28 hex`** & **`Badge túi đồ`** + 6 phím Win32 (`F9/F6/F7/F8/F5/Shift+F5`) |
| `tft_vn_coach/templates.py` | ~655 | `TemplateLibrary` v1.6.4: sync song song 94 splash Data Dragon → `shop_templates.npz` + `portraits_rgb.npz` (ảnh màu 56×42 RGB), pre-cache `_templates_norm_T` liên tục + `sliding_window_view` + **`match_shop_slots_batch()` 1-SGEMM BLAS (`7,75 ms` cho cả 5 ô, nhanh hơn 9,5× so với `cv2.matchTemplate`)**, 3 vùng tin cậy, ô trống mean/std, metric ô xám P80+ratio; chỉ phân biệt Akali |
| `tft_vn_coach/capture.py` | ~1925 | `--capture` + `is_tft_game_window` / `win32_foreground_info` / `has_tft_game_window` (**không dùng `OpenProcess`**, nhận diện bằng Win32 `EnumWindows` + `GetWindowTextW` + `GetClassNameW` + `ntpath.basename` đa nền tảng): poll 3 tầng, trigger tự chụp + F8 chụp tay + chẩn đoán OCR mù/màn hình đen, che đen mặc định, lưu full JPEG 95 4:4:4 + band/crop PNG, Ctrl+C đóng zip |
| `tft_vn_coach/llm_setup.py` | ~346 | Tự setup LLM: tìm model, verify SHA-256, tải llama-server (chống zip-slip), khởi động, chờ `/health` (chỉ stdlib) |
| `tft_vn_coach/ab_test.py` | ~231 | A-B harness prompt verbatim vs viết lại (+ `ab_seed_states.json`, 60 seed) |
| `setup_llm.py` | ~11 | Wrapper mỏng để `run.bat` gọi `llm_setup` |
| `run.bat` / `stop_llm.bat` | ~140 | ASCII thuần + CRLF; ưu tiên `.venv` rồi Python 3.12; [1/3] cài thư viện → [2/3] setup LLM → [3/3] sync MetaTFT + overlay |
| `tests/test_all.py` | ~6445 | **206 kiểm tra** end-to-end (mẫu số `[n/206]` thống nhất; `[181]`–`[192]` v1.5.1; `[193]`–`[201]` v1.6.1 Lớp phủ 3 lớp + vá LLM chọn lõi + khóa Read-Only; `[202]` v1.6.2 poll burst `65 ms` + `Log AI` + `F5`; `[203]` v1.6.3 5 vá realtime Stage 3-5/4-3; `[204]` v1.6.4 tối ưu hiệu suất 40 repo mẫu; **`[205]`** v1.6.5 nhận diện túi trang bị Set 19 `jcc_s18` 10 ô VN + stack badge + `?` trung thực + offline; **`[206]`** v1.6.5 chiếu sàn 28 ô hex + tự ẩn giao tranh/đi chợ/lõi + `detect_combat_phase` + badge `GHÉP TRƯỚC`/`★ ẤN BÀI`/`?` + hàng đợi đồ tự động + `on_select_pin`) |
| `data/cache/` | — | Cache MetaTFT đóng gói sẵn để chạy offline lần đầu (20 file JSON: 5 file gốc + 15 `comp_details`) |
| `regions_reference.json` | — | Tọa độ vùng đọc tham khảo 1920×1080 |
| `q11-repos-verification.md`, `q12-cdragon-verdict.md` | — | Biên bản kiểm chứng (repo overlay; CommunityDragon Set 19: CHƯA chứng minh được — không dựa vào) |

**Kiểu dữ liệu trung gian:** `vision` trả `HudSnapshot` (dataclass, trong
`vision.py`) → `main.py` dựng **state dict** → `coach._normalise_state`
chuẩn hóa trước khi dùng. State là dict thường, không phải dataclass — thêm
field mới thì sửa cả nơi dựng state lẫn `_normalise_state` và validator.

**File runtime** (sinh ra khi chạy, không nằm trong zip phát hành; gốc = thư
mục chứa `main.py`):

| Đường dẫn | Là gì |
|---|---|
| `config_regions.json` (gốc) | Tọa độ vùng đọc người dùng chỉnh + vị trí overlay (`overlay_x/y`); hỏng → lùi mặc định, sao lưu thành `.bad` |
| `debug_crops/` (gốc) | Ảnh chụp vùng đọc khi `--calibrate`, lưu 1× để đo tọa độ thật |
| `coach_error.log` (gốc) | stderr của mọi bước `run.bat` (cài thư viện, setup LLM, sync, overlay) |
| `llm_server.log` (gốc) | Log của `llama-server` do `llm_setup` khởi động |
| `llama/` (gốc) | `llama-server.exe` + DLL, `run.bat` tự tải lần đầu |
| `tft-qwen3-0.6b-q8_0.gguf` (gốc hoặc `models/`) | Model LLM người dùng tự bỏ vào; `find_model` tìm gốc → `models/` → bất kỳ `*.gguf` |
| `data/cache/*.json` | Cache MetaTFT (xem TTL ở mục 4) |
| `data/templates/` | `shop_templates.npz` + `manifest.json` tải lúc sync (TTL 7 ngày); thiếu/hỏng → tắt đối chiếu template, chạy như v1.3.2 |
| `capture-YYYYMMDD-HHMMSS/` + `tft-coach-capture-*.zip` (gốc) | Dữ liệu `--capture` 1 trận (ảnh + metadata) để gửi hiệu chỉnh; full/band đã che đen mặc định (`--no-redact` để tắt), vẫn cảnh báo riêng tư trong README.txt của gói |
| `.venv/` & `SESSION_REPORT_*.txt` (gốc) | Môi trường Python 3.12 cục bộ và biên bản tổng hợp phiên dev/test; loại trừ khi đóng gói zip phát hành |

Luồng dữ liệu: F9 → `vision` chụp + OCR → state → `coach.advise_round`
(MetaTFT chọn đội hình + LLM ra plan → validator kiểm/sửa) → `overlay` hiện chữ.
MetaTFT sync/prefetch chỉ ở startup/`--sync`, **không bao giờ trong lúc chơi**
(trong trận chỉ đọc cache).

## 4. Bẫy đã biết (đọc kỹ, toàn bộ đều đã dính thật)

- **GitHub `/releases/latest` của llama.cpp là bẫy:** trả về v1.1.1 chỉ có
  `nightly-tag.txt`, không có binary. Binary nằm ở tag `bNNNN`; phải quét
  `/releases?per_page=10` tìm asset `^llama-.*-bin-win-cpu-x64\.zip$`.
  Repo là `ggml-org/llama.cpp` (`ggerganov/llama.cpp` đã biến mất).
  Giải nén **toàn bộ** zip llama-server (exe cần DLL đi kèm).
- **Model:** `tft-qwen3-0.6b-q8_0.gguf`, 639.447.008 byte, SHA-256
  `3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1`.
  Link `raw.githubusercontent.com` trả về pointer Git LFS 134 byte, không phải
  model — phải dùng `media.githubusercontent.com`. `validate_model` chặn file
  <100 MB và sai SHA-256. Model **không** nằm trong zip phát hành.
- **Python 3.12** (`run.bat` tự dò và giới hạn `<3.13`). `rapidocr-onnxruntime`
  ghim `==1.4.4`: bản mới nhất trên PyPI tính đến 12/12/2026 (`Requires-Python: >=3.6,<3.13`,
  **không cài được trên Python 3.13+**) và là bản duy
  nhất đã verify wheel (3 file .onnx đi kèm, không tải model lúc chạy).
  Chỉ bump sau khi verify lại wheel của bản mới + cài thử trên Python đích.
- **RapidOCR không có whitelist API** (đã kiểm source wheel 1.4.4): lọc số
  bằng hậu xử lý + kiểm khoảng giá trị, đừng tìm option whitelist.
- **Cache TTL:** mặc định **12 giờ** (`ttl_hours=12.0`), riêng `comps_data`
  **24 giờ**; độ cũ tính theo **mtime của file**, `saved_at` được ghi nhưng
  không bao giờ được đọc (điểm yếu đã biết: copy file cache làm mới mtime).
  Cache đóng gói có metadata `{"patch":"19.1c","saved_at":1797028133}`.
  Ghi cache phải atomic (temp → flush/fsync → `os.replace`), mỗi key một file
  + lock riêng (5 worker prefetch từng gây race condition).
- **Tiền tố `DA_*`/`TFT19_*`** chỉ là heuristic ưu tiên khi tra cứu (có dòng
  `DA_*` thì bỏ dòng legacy, ghi log), không phải hợp đồng ổn định qua các
  patch. Runtime **chỉ log cảnh báo, không assert** — assert thuộc về test;
  đừng thêm assert runtime vào đường sync, MetaTFT đổi tiền tố bất ngờ sẽ làm
  app chết ngay lúc mở thay vì degrade êm.
- **Akali có 2 biến thể 5 vàng:** tách "tộc/hệ có thể có" (tra cứu) khỏi
  "tộc/hệ đóng góp trên bàn" (đếm); mặc định chỉ đếm 1 tộc/hệ chính, không
  cộng Freestyle + K/DA + True Damage cùng lúc.
- **Hotkey Tk phải đăng ký trong thread message-loop của chính nó** (lỗi P0
  cũ: đăng ký sai thread → F9 không bao giờ kích hoạt). Giữ reference chống GC
  cho native event filter của PySide6 và binding của Tk.
- **Client TFT VN độc lập (`TFTClient-Win64-Shipping.exe`, đã kiểm chứng trận thật 12/12/2026):**
  - Tiêu đề cửa sổ là `'TFT  '` với class `'UnrealWindow'` (KHÔNG phải `'League of Legends'`). Từ v1.5.1, `capture.py` bỏ hoàn toàn `OpenProcess` vào tiến trình game — `win32_foreground_info()` chỉ hỏi `GetWindowTextW` + `GetClassNameW`, và `is_tft_game_window(title, exe_path="", class_name="")` dùng `ntpath.basename` đa nền tảng + nhận diện `UnrealWindow`/`RiotWindowClass` (loại trình duyệt `Chrome_WidgetWin_1`). Đã kiểm chứng trực tiếp khi Vanguard đang chạy (`hwnd=329440, title='TFT  ', class='UnrealWindow' → True`).
  - **Tọa độ đã hiệu chỉnh máy thật 1920×1080 Borderless, DPI 100%** (trong `vision.py` `DEFAULT_REGIONS_1920x1080` + `regions_reference.json`):
    - Shop tên (`shop_1..5`): `x = 550 / 751 / 953 / 1155 / 1357`, `y=1044, w=145, h=28` (đúng lệch +68..+71px so với template legacy, khớp JinChanChanTool current).
    - Shop art (`shop_art_1..5`): `x = 548 / 750 / 952 / 1154 / 1356`, `y=928, w=192, h=114` — khớp template Data Dragon **0.85–0.93** (margin 0.31–0.57, kể cả pair-glow Karthus 0.889), ô trống mean≈8.5 std≈6.1.
    - `gold`: `[1005, 882, 65, 30]` + **`preprocess_gold_digits()`**: TFT căn giữa `[đồng xu vàng] [số trắng]` nên khi vàng có 1 chữ số (vd `4`), đồng xu vàng nằm sát mép trái từng bị OTSU đọc nhầm thành `'9'` (`4` → `94`!). Lọc bỏ pixel vàng ấm (`R - B >= 55`), giữ chữ trắng trên kênh xanh lam + tự crop sát ngang giúp đọc đúng 100% cả 1, 2 và 3 chữ số (`2`, `3`, `4`, `29`, `105` với confidence `0.995–0.999`), kèm cổng `confidence >= 0.50` loại nhiễu vòng đi chợ/trước khi mở shop. `level`: `[336, 878, 86, 36]` (`"Cấp N"`); `xp`: `[458, 880, 72, 30]`.
    - `stage`: `[745, 4, 130, 28]` (rộng đủ cho cả Stage 1 ở `x≈826` lẫn Stage 2+ ở `x≈767`); `parse_stage()` ưu tiên regex `([1-9])\s*-\s*([1-9])`.
    - `hp`: **di chuyển dọc theo thứ hạng 1–8** ở bảng điểm bên phải (`y≈187..747`)! `detect_player_hp_rect()` dò đường viền vàng ánh kim trên+dưới của thanh máu người chơi ở `x=1780..1830` (bên trái toàn bộ avatar đối thủ ở `x≥1855`, miễn nhiễm vòng lửa chuỗi thắng/avatar vàng), trả `[1780, y, 54, 30]` (đọc đúng 8/8 khung hình khi bảng điểm hiện, confidence 0.978–0.996; khi người chơi bấm xem thông số tướng — Unit Inspector mở đè bảng điểm bên phải — `hp` trả `None` an toàn).
    - `augment_1..3`: `[390, 528, 285, 36]`, `[820, 528, 285, 36]`, `[1250, 528, 285, 36]` (vị trí thật ở `y=535`, không phải `410`; OTSU rec-only khớp 3/3 lõi tiếng Việt vòng 4-2).
    - **Cột Tộc/Hệ bên trái (`TRAIT_PANEL_RECT = (111, 264, 121, 480)`, bước dọc cố định `53px`, tối đa 9 hàng):** đọc rec-only 1× OTSU trực tiếp không cần `det` (~165–325 ms). Hàng tộc/hệ kích hoạt có chữ số đếm ngay đầu dòng tên (`"3Pentakill"`, `"2 Dung Si"`); hàng chưa kích hoạt đọc số từ dòng phụ `22px` phía dưới (`"1/2"`, `"2/3"`). Cổng tương phản `std >= 8.0` bỏ qua khung trống/ảnh test tổng hợp với 0 lần gọi OCR và vẫn đọc **8/8 (100%)** kể cả trên màn hình chọn lõi 4-2 nền tối! Lưu ý bẫy Unicode đã sửa: `normalize_trait_key()` phải gọi `strip_accents()` trước để `Đ`/`đ` → `d` (vd `"Đồ Tể"` → `"dote"` → `Slayer`, `"Dũng Sĩ"` → `"dungsi"` → `Juggernaut`), đồng thời tra khớp chính xác trước để `"8-Bit"` không bị cắt mất số `8`.
- **Hiệu năng RapidOCR & LLM E2E (đo trên máy thật 12/12/2026):**
  - Chạy `RapidOCR()` mặc định (`det+cls+rec` + upscale 3× + 5 thread song song) tốn **12,4–15,1 giây/khung hình** do DBNet chạy trên từng crop nhỏ và tranh chấp thread ONNX.
  - Chuyển sang **`RapidOCR(use_det=False, use_cls=False, use_rec=True)` ở tỉ lệ 1× + OTSU tuần tự** (`_rapid_rec_only=True`): giảm xuống **~0,35–0,42s** (HUD+Shop+Template) và **~0,54–0,88s** khi bật thêm đọc Cột Tộc/Hệ trái (`+0,17–0,32s`).
  - **Độ trễ LLM thực tế (`llama-server` Qwen3-0.6B trên CPU khi chạy song song trận TFT thật 19 phút 51 giây, 19 lượt gọi):** `min 3,13s | TB 5,17s | max 6,39s` (`prompt TB 1,53s / 157 tok`, `eval TB 3,64s / 89,4 tok` ở tốc độ `24,44 tok/s`, `n_threads=4`, `n_slots=4`, `0` lỗi, `0` truncated; riêng màn hình chọn lõi 4-2 không gọi LLM nên chỉ **~0,48–0,88s**). Đây là nút cổ chai lớn nhất hiện tại — hướng tối ưu đầu tiên: thử `-np 1` (1 slot thay vì 4), tối ưu `-t` theo số nhân CPU thực, và đo tác động thinking budget bằng `ab_test.py`.
- **PySide6 Overlay, Win32 Hotkey & `ctypes` 64-bit Windows (đã sửa & kiểm chứng live 12/12/2026):**
  - `Win32HotkeyFilter.nativeEventFilter` trong PySide6 nhận `eventType` kiểu `QByteArray` (`b"windows_generic_MSG"`), `message` kiểu `shiboken6.VoidPtr` (dùng `MSG.from_address(int(message))`), và bắt buộc trả tuple `(bool, int)`.
  - Mọi hàm Win32 `ctypes` (`GetCurrentProcess`/`SetPriorityClass`, `GetForegroundWindow`, `RegisterHotKey`, `GetParent`/`SetWindowLongW`, `SetWindowDisplayAffinity`) phải khai báo đầy đủ `argtypes`/`restype` 64-bit (`wintypes.HANDLE`/`HWND`).
  - **3 bẫy overlay PySide6 thật trên Windows 11 đã bắt & sửa trực tiếp trong trận:** (a) `QLabel(wordWrap=True)` + `adjustSize()` không khóa rộng bị co thành dải dọc `161×558` và báo `QWindowsWindow::setGeometry` → sửa bằng `win.setFixedWidth(444)` + `label.setFixedWidth(420)`; (b) overlay mở mặc định ở `(20, 80)` có thể che bảng Tộc/Hệ của chính mình khi chụp `mss` → gọi `exclude_window_from_capture(hwnd)` (`WDA_EXCLUDEFROMCAPTURE = 0x11`, chỉ áp dụng lên cửa sổ overlay của chính coach) sau mỗi `show()` để `mss` nhìn xuyên qua overlay; (c) mở overlay mà nhận focus sẽ làm Windows Taskbar (`y=1040..1080`) bật đè lên thanh tên shop `shop_1..5` (`y=1044..1072`) → thêm `WA_ShowWithoutActivating` + `WindowDoesNotAcceptFocus` khi ở chế độ xuyên chuột.
- **LCU `:2999` đã kiểm chứng live 12/12/2026 trên `TFTClient-Win64-Shipping.exe`:** kết nối `https://127.0.0.1:2999/liveclientdata/allgamedata` **timeout (không mở cổng)** — xác nhận kết luận GijungKim: client TFT độc lập không có LCU `:2999`, không dựa vào nó.
- **Ghế chờ là mô hình 3D, không phải icon 2D:** 9 ô ghế hiển thị tướng 3D
  trên sàn đấu; template icon Data Dragon không đọc được ghế (thử nghiệm
  giả lập 94/94 chỉ đúng cho asset 2D: thẻ shop, khay đồ, cột Tộc/Hệ).
  Đọc ghế là bài toán riêng ở v1.4b, cần ảnh thật trước.
- **`run.bat`:** chặn chạy từ UNC (dùng `goto`, không dùng dấu `)` chưa escape trong khối `(...)`), ưu tiên `.venv\Scripts\python.exe` rồi `py -3.12` / `python` (chỉ nhận Python 3.12 vì `rapidocr-onnxruntime==1.4.4` yêu cầu `<3.13`), ghi stderr thật vào `coach_error.log`, chỉ sync khi cache thiếu/hết hạn. Nội dung `.bat` là **ASCII thuần không dấu + CRLF** (có test `[151]` khóa).

## 5. Chạy, test, phát hành

- **Môi trường dev:** Python **3.12** (`<3.13`, do `rapidocr-onnxruntime==1.4.4`), `pip install -r requirements.txt`
  (`.venv\Scripts\python.exe` được `run.bat` ưu tiên tự động nếu có).
- **Chạy:** giải nén → bỏ model cạnh `run.bat` → double-click `run.bat`
  (tự cài thư viện, tự tải/khởi động llama-server, sync MetaTFT, mở overlay).
  Không model vẫn chạy chế độ MetaTFT.
- **Demo:** `python main.py --demo` (trạng thái mẫu Set 19, exit 0 là đạt;
  có cache thì chạy được cả offline).
- **Test:** chạy từ thư mục gốc dự án (`Set-Location` về thư mục chứa `main.py` trước vì `[42]` sinh subprocess import `main`):
  - Offline (dùng cache đã sync, không cần mạng): `python tests/test_all.py --offline` (**200/200 PASS**; nếu thiếu `data/cache/` sẽ báo rõ chạy `python main.py --sync` rồi thoát êm code 1, không traceback).
  - Đầy đủ (có mạng sync MetaTFT live): `python tests/test_all.py`.
  Chạy test **trước và sau** mỗi thay đổi; thêm tính năng thì thêm kiểm tra đánh số tiếp theo, không sửa số cũ.
- **Calibrate:** `python main.py --calibrate` chụp vùng 1920×1080 ra
  `debug_crops/` để căn tọa độ.
- **Capture:** `python main.py --capture` chơi 1 trận tài khoản phụ, F8 chụp
  tay, Ctrl+C đóng gói zip dữ liệu Giai đoạn 0 (xem README mục v1.4.2);
  `--no-redact` tắt che đen tự động.
- **Đóng gói zip (cập nhật theo Spec v1.5 mục 2.8):** gồm source + `regions_reference.json` +
  `README.md` + `LICENSE` + `AGENT.md` + `q11-repos-verification.md` + `q12-cdragon-verdict.md`;
  **loại trừ** `.venv/`, `llama/`, model `.gguf`, `data/cache/` (người nhận chạy `python main.py --sync`
  một lần có mạng trước khi chạy `--offline`), `data/templates/` (tự tải lúc sync),
  `__pycache__/`, `debug_crops/`, `coach_error.log`, `llm_server.log`,
  `SESSION_REPORT_*.txt`, `config_regions.json` của máy dev,
  thư mục `capture-*/` + `tft-coach-capture-*.zip`, ảnh trận thật.
  Bump version ở tiêu đề README + thêm mục changelog + cập nhật số test trong
  README. Giải nén zip ra thư mục sạch và chạy lại toàn bộ test + demo từ bản
  đã giải nén trước khi giao.

## 6. Giới hạn hiện tại (nói thẳng với người dùng, đừng hứa quá)

- **Chưa đọc được từng tướng trên bàn/ghế chờ 3D và khay đồ đang chờ ở chế độ live:**
  từ 12/12/2026 coach **đã đọc được cột Tộc/Hệ bên trái** (kể cả trên màn hình chọn lõi 4-2) để khớp đội hình MetaTFT theo tộc/hệ thực tế của người chơi (`Heartsteel Sett`, `Pentakill Kayle`...) và gửi thẳng `Tộc/hệ:` vào prompt LLM. Tuy nhiên vì `board=[]`/`bench=[]`, validator vẫn sẽ gỡ `carry`/`front` mà LLM đề xuất nếu chưa có trên bàn, và chưa đọc được khay đồ chờ để gợi ý ghép BiS trực tiếp trong trận.
- **Ngưỡng Akali & ô xám (unaffordable) vẫn là tạm (provisional):** tọa độ `shop_1..5`, `shop_art_1..5`, HUD, HP động, `augment_1..3` và cột Tộc/Hệ đã hiệu chỉnh trên máy thật 1920×1080 DPI 100%, nhưng chưa thu được ảnh thật có Akali trong shop và ô xám thiếu tiền để chốt ngưỡng cuối; template không bao giờ đè tên OCR.
- **Độ phân giải & DPI:** chỉ hỗ trợ 1920×1080 Borderless, Windows DPI scaling 100% (`preflight_check` cảnh báo ngay lúc mở nếu lệch). `--capture` mặc định che đen tên người chơi/chat trên full/band nhưng vẫn có thể lộ thông tin ngoài vùng che.
- MetaTFT cần mạng cho lần sync đầu (cache đóng gói đỡ được lần chạy đầu offline).
- LLM 0.6B chạy CPU: plan vòng dùng được, chọn lõi ổn, kinh tế yếu, chọn đồ
  không đáng tin (validator + BiS MetaTFT là lớp đỡ). Đừng kỳ vọng nó trả lời
  kiến thức.

## 7. Lộ trình phát triển (thực tế, có cổng kiểm chứng)

### Giai đoạn 0 — Kiểm chứng máy thật (ĐÃ PASS PHẦN LỚN 12/12/2026)
- **Đã PASS trên trận thật (`TFTClient-Win64-Shipping.exe`, 1920×1080 Borderless, DPI 100%, Python 3.12.16 `.venv`):**
  - `setup_llm.py` tải + khởi động `llama-server` OK (`http://127.0.0.1:8080`), `--demo` kết hợp LLM + MetaTFT chạy OK.
  - `import cv2` = `5.1.0` (có sẵn qua `rapidocr-onnxruntime==1.4.4`), `PySide6 6.12.1`, `RapidOCR` warm-up 1,1s không lỗi DLL.
  - Hiệu chỉnh 100% tọa độ `shop_1..5`, `shop_art_1..5`, `gold`, `level`, `xp`, `stage`, `hp` (động theo viền vàng bảng điểm), `augment_1..3` (vòng 4-2 tiếng Việt).
  - Đo chính xác **62/62 trường (100,0%)** trên 7 ảnh trận thật (vòng 1-4, 2-3, 2-6, 3-1, 3-3, 4-1, 4-2 lõi; gồm pair-glow Karthus 0.889, 2 từ Renata Glasc, ô trống, vàng 3 chữ số 105, máu di chuyển hạng 1–8).
  - Độ trễ Vision (OCR + Template + Tộc/Hệ): **~0,45–0,76s** (từ 12,4–15,1s gốc → tối ưu ×64 bằng rec-only OTSU); + LLM CPU (`TB 5,17s`, `min 3,13s`, `max 6,39s` trên 19 lượt gọi trận thật) → riêng chọn lõi 4-2 không gọi LLM chỉ **~0,48–0,88s**.
  - **Cột Tộc/Hệ trái (Giai đoạn 2a — ĐÃ XONG & KIỂM CHỨNG E2E 12/12/2026):** đọc 100% tộc/hệ trận thật (`Heartsteel 2/Encore 1/Slayer 1/Collab 1` ở 1-4 → `Heartsteel Sett`; `Pentakill 3/Juggernaut 2/...` ở 2-6 & 3-1 → `Pentakill Kayle`, LLM gợi ý mua đúng `Karthus`, `Swain, Olaf` thay vì đội mặc định `Bodyguard Jax`; 8/8 tộc/hệ trên màn chọn lõi 4-2 nền tối; 7/7 tộc/hệ + 5/5 shop + `RAW_LOG: []` ở vòng 3-2 live khi overlay đang mở đè `(20, 80)`).
  - LCU `:2999`: xác nhận **không tồn tại** trên client TFT độc lập (`timed out`).
  - PySide6 `RegisterHotKey` + `Win32HotkeyFilter` (`QByteArray`/`VoidPtr`) + `WDA_EXCLUDEFROMCAPTURE` + `WA_ShowWithoutActivating` đã chạy live liên tục **19 phút 51 giây trọn 1 trận thật** (**19 lượt gọi F9/LLM**, `0` crash, `0` cảnh báo geometry, `0` truncated; `llama-server` CPU 4 thread đạt `TB 24,44 tok/s`, `TB 5,17s/lần`).
- **Còn lại ở Giai đoạn 0 (chưa đo đủ mẫu):**
  - Chưa bắt được ảnh thật có **Akali** trong shop và **ô xám (không đủ tiền mua)** để hiệu chỉnh ngưỡng `GRAYED_RATIO_MAX` và điểm Akali thực tế (chạy `--capture` trọn 1 trận sẽ tự thu).
  - Chưa test đường **Tkinter fallback** trực tiếp trong trận thật (PySide6 đã PASS ~20 phút live).
  - Chưa chạy A-B test `python -m tft_vn_coach.ab_test` (60 seed) trên `llama-server` thật.

### Giai đoạn 1 — Làm cứng (đã xong phần lớn)
- **ĐÃ XONG (12/12/2026):** cờ `--offline` cho `tests/test_all.py` (**167/167 PASS**), preflight check độ phân giải 1920×1080 + Windows DPI scaling 100%, thanh đo độ trễ ở chân overlay (`Độ trễ: OCR ... · LLM ... · Tổng ...`), tải song song 94 template Data Dragon (~11s), dọn `MssFrameProvider.close()`, chống zip-slip `llm_setup`, `run.bat` ASCII+CRLF+`.venv`, đọc **cột Tộc/Hệ trái** + khớp đội hình theo tộc/hệ + sửa `ocr_status_line` màn hình chọn lõi, **bộ lọc chữ trắng triệt đồng xu vàng `preprocess_gold_digits()`**, lọc nhiễu shop < 2 chữ cái, và **cứng hóa overlay PySide6** (`setFixedWidth(444)` + `WDA_EXCLUDEFROMCAPTURE` + `WA_ShowWithoutActivating`/`WindowDoesNotAcceptFocus`).
- **Ưu tiên tiếp theo (Giai đoạn 1 & 2a, xem thêm `SESSION_REPORT_20261212.txt`):**
  1. **Tối ưu độ trễ LLM (`llama-server`):** hiện TB `5,17s` (`n_slots=4`, `n_threads=4`) trên CPU khi chạy cùng game → thử `-np 1`, tinh chỉnh `-t` theo nhân CPU thực, và đo tác động thinking budget bằng `ab_test.py` (60 seed) để kéo về mục tiêu ≤2,5s mà không giảm chất lượng JSON.
  2. **Đọc khay đồ bên trái (Item Bench, `x=0..65, y=240..800`):** asset 2D cố định còn lại của Giai đoạn 2a để điền `waiting_items` và gợi ý ghép BiS trực tiếp trong trận.
  3. **Thu mẫu thật còn thiếu (`--capture`):** bắt Akali + ô xám thiếu tiền, chốt ngưỡng `GRAYED_RATIO_MAX` và 3 vùng điểm Akali; test đường Tkinter fallback trong trận.
  4. **Làm cứng còn lại:** **In-game gate** (template nhỏ cố định nút Đổi lại/đồng xu) tránh gọi LLM ngoài sảnh; **golden screenshots hồi quy** (đã che tên) cho `vision.py`; đổi `PySide6` → `PySide6-Essentials` (giảm ~165 MB); chuyển Cache TTL từ `mtime` sang `saved_at`.

### Giai đoạn 2 — Đọc trạng thái bàn (v1.4, việc lớn nhất)
Ba điều **không** làm nền: (a) **shop-diff tracking** suy luận mua/bán từ
thay đổi shop — coach chỉ chụp khi bấm F9, giữa 2 lần bấm người chơi có thể
nhặt tướng đi chợ/mở hòm/nhận lõi/roll nhiều lần, suy luận sẽ trôi dây chuyền;
chỉ dùng làm tín hiệu phụ trợ. (b) **Template matching 28 ô bàn đấu** — mô
hình 3D xoay, chồng lấn, hiệu ứng kỹ năng, khớp 2D sẽ sai rất nhiều.
(c) **Đọc ghế chờ bằng icon 2D** — ghế chờ hiển thị mô hình tướng **3D**
đứng trên sàn (đổi góc theo arena skin, animation, sáng 2★/3★, thanh máu,
Linh Thú che), không phải icon Data Dragon; template 2D chỉ áp dụng cho
asset 2D thật: thẻ shop, khay đồ, cột Tộc/Hệ. (Điểm mù này do Gemini bắt
được 12/12/2026 sau thử nghiệm giả lập — đừng lặp lại.)
Thứ tự thực tế:
1. **v1.4a — Asset 2D chắc ăn:** đối chiếu chéo shop bằng template splash +
   cột Tộc/Hệ (Trait Panel) + khay đồ (Item Bench), đều là chữ/icon 2D vị
   trí cố định. Template shop: crop **vùng sạch** phía trên/phải của thẻ, né
   chữ+icon Tộc/Hệ đè góc trái-dưới (30–45% thẻ) và thanh tên/giá ở đáy;
   pair-glow và khung crop riêng của Riot là rủi ro còn lại, đo lại bằng
   golden screenshots. Template tải từ Data Dragon lúc `--sync`, tiền xử lý
   về đúng kích thước crop rồi lưu **1 file .npz nén <1 MB** (không đóng gói
   ~12 MB PNG vào zip). Phân biệt 2 biến thể Akali bằng template (OCR tên
   không thể). Ô trống/đã mua phát hiện trước bằng độ sáng trung bình + độ
   lệch chuẩn của crop (NCC zero-mean có thể khớp giả nền tối 0,28–0,38),
   không dựa riêng điểm NCC. Thiếu tiền: chính là vàng OCR < giá tướng; ô
   xám (Giai đoạn 0) chỉ đối chiếu phụ.
   Số đo giả lập 12/12/2026 (artwork Set 19 thật, ô ghép có nhiễu; chưa phải
   client thật): shop splash 96×56 khớp NCC đúng 94/94, margin min 0,19,
   ~14 ms/ô tìm lệch ±2px bằng numpy thuần; `cv2` nhiều khả năng đã có sẵn
   qua dependency của rapidocr-onnxruntime (kiểm tra ở Giai đoạn 0) thì dùng
   `cv2.matchTemplate`. Ngưỡng tin cậy là **ứng viên, chưa chốt cứng** —
   Akali tự khớp chỉ 0,52 nên cổng best ≥0,6 sẽ loại nhầm; dùng 3 vùng
   (tin cậy cao / mơ hồ → đối chiếu OCR, riêng Akali ưu tiên template /
   không nhận diện → bỏ qua) và hiệu chỉnh trên golden screenshots.
2. **v1.4b — Ghế chờ 3D (khảo sát riêng, khó hơn hẳn):** chỉ bắt đầu sau khi
   có bộ ảnh ghế thật từ Giai đoạn 0; hướng khả thi là classifier nhẹ ONNX
   sau khi đo CPU, không phải NCC icon 2D. Nhãn độ tin cậy trong gợi ý
   ("đọc được ghế 7/9") để người dùng biết phần nào là suy luận.
ONNX/YOLO chỉ khi số đo CPU cho phép; không đưa model vision nặng vào máy
người dùng khi chưa đo.

### Giai đoạn 3 — Chất lượng gợi ý (v1.5)
- Nhịp kinh tế rule-based: cửa sổ lên cấp/roll theo vòng, dựa trên state đọc được.
- Nguồn thống kê lõi thứ hai nếu `top_augments` của MetaTFT vẫn rỗng.
- **Chế độ thu gọn + phím ẩn/hiện nhanh (vd F10):** pha rolldown không kịp đọc
  đoạn dài — bản gọn chỉ 3 dòng (MUA / BÁN / ĐỒ).
- Nâng cấp model LLM: **cảnh báo độ trễ** — `llama-server` chạy CPU song song
  với game; nhảy từ 0.6B lên 1.5B–3B dễ đẩy độ trễ F9 lên 4–8 giây, quá chậm
  trong 30 giây chuẩn bị vòng. Ưu tiên rule kinh tế + MetaTFT trước; đổi model
  chỉ khi đo được độ trễ vẫn trong ngân sách (≤2,5 giây ở Giai đoạn 0).

### Giai đoạn 4 — Chuyển mùa (Set 20)
Checklist: tham số set của MetaTFT, map lại tướng/tộc/hệ/đồ, dựng lại bảng tra
cứu tiếng Việt, danh sách lõi mới, test hồi quy bằng state ghi sẵn (kho
`--capture` ở Giai đoạn 1), lưu trữ cache Set 19. Biến checklist thành script
`check_set.py`: một lệnh báo ngay tướng/đồ/lõi nào thiếu mapping. Không giả
định tiền tố nội bộ (`DA_*`/`TFT19_*`) còn đúng.

### Giai đoạn 5 — Đóng gói/UX (khi đã ổn định)
- Đa độ phân giải: định nghĩa vùng đọc ở gốc 1920×1080 rồi scale kèm offset
  theo độ phân giải thật (mẫu kiến trúc đã có tiền lệ sản xuất), cổng "độ
  phân giải được hỗ trợ" trong preflight thay vì gợi ý sai; test 2560×1440
  thật. **Bẫy tỷ lệ khung:** màn khác 16:9 (laptop 16:10, ultrawide 21:9)
  UI TFT scale theo chiều cao và neo cạnh, không co giãn tuyến tính độc lập
  X/Y — tách công thức 16:9 thuần vs khác tỷ lệ; xử lý DPI scaling
  125%/150% ở Giai đoạn 0–1 trước khi nghĩ đa độ phân giải.
- Kiểm tra bản mới (so version, chỉ thông báo, không tự tải/ghi đè).
- Đóng gói: Nuitka onefile có tiền lệ thật (tool S18 đóng 95 MB) nhưng nặng
  và build phức tạp — ghi nhận là phương án, không khuyến nghị; `run.bat`
  vẫn là đường chính (xem non-goals về PyInstaller).

### Không làm (non-goals)
Đọc/ghi bộ nhớ game hay gọi `OpenProcess` vào game; dùng vàng từ LCU làm nguồn chính; phụ thuộc
CommunityDragon cho Set 19 (chưa chứng minh được); template matching bàn đấu 3D; đọc ghế chờ bằng icon 2D;
**PyInstaller/Nuitka** (PySide6 + RapidOCR đóng gói rất nặng, hay bị Windows
Defender xóa nhầm false-positive, trong khi `run.bat` nhẹ và minh bạch —
chỉ xét lại nếu có nhu cầu thật); hứa hẹn tỉ lệ thắng; auto-click/auto-buy
(`SendInput` bị Riot Vanguard chặn mã lỗi 87 — đã gỡ bỏ hoàn toàn từ v1.6.1,
Coach giữ 100% chỉ đọc màn hình thuần túy).

## 8. Cách làm việc cho công cụ AI

- Đọc file này + README + code liên quan **trước** khi sửa; sửa nhỏ, kèm test.
- **Bắt buộc tra cứu 2 gói repo tham khảo cục bộ** (`../reference-repos/` [19 repo] và
  `../reference-repos-cu/` [21 repo]) trước khi tự viết bất kỳ mô-đun mới nào; có code
  dùng được thì lấy/dịch/chỉnh từ đó và ghi rõ nguồn trong báo cáo phiên.
- Dữ kiện game (tướng/đồ/lõi/patch) phải kiểm chứng từ MetaTFT/Data Dragon
  trực tiếp, không đoán từ trí nhớ.
- Giữ chuỗi UI tiếng Việt; giữ thứ tự gợi ý và các luật cứng ở mục 2.
- **Encoding:** mọi `.py`/`.json`/`.md` là UTF-8 **không BOM**; mở file trên
  Windows luôn truyền `encoding="utf-8"` (tránh lỗi cp1252). File `.bat` giữ
  ASCII không dấu + line-ending CRLF — đổi encoding/line-ending là hỏng
  `run.bat` trên máy người dùng.
- Báo cáo trung thực: test nào chạy, kết quả bao nhiêu, phần nào chưa kiểm
  chứng được trên máy thật thì nói rõ là chưa. Test đỏ vì không mạng thì ghi
  rõ là đỏ vì mạng, không sửa test cho xanh.
- Khi không chắc về phạm vi (chặn ai, sửa ở đâu), hỏi lại thay vì đoán.
