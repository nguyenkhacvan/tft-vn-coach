# TFT VN Coach

[![Version](https://img.shields.io/badge/version-1.6.5-blue)](https://github.com/nguyenkhacvan/tft-vn-coach)
[![Tests](https://img.shields.io/badge/tests-206%2F206-brightgreen)](#kiểm-thử)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-lightgrey)](#yêu-cầu-hệ-thống)
[![License](https://img.shields.io/badge/license-GPL--3.0-green)](LICENSE)

Lớp phủ huấn luyện **Đấu Trường Chân Lý (Teamfight Tactics)** cho client Việt Nam.
Ứng dụng đọc màn hình bằng OCR và template matching, đối chiếu dữ liệu meta
MetaTFT Set 19, rồi hiển thị gợi ý tiếng Việt ngay trong trận: mua gì trong
shop, chọn lõi nào, ghép đồ ra sao, đặt tướng ở đâu.

> **Read-only tuyệt đối.** Không đọc bộ nhớ game, không tự bấm phím/chuột,
> không can thiệp client. Mọi quyết định vẫn là của người chơi.

## Tính năng

| Nhóm | Chi tiết |
|---|---|
| Shop | Badge màu neo 5 ô shop — LÕI / THUỘC BÀI / BỎ / GIỮ MÁU, kèm đếm pool còn lại |
| Lõi | Tier thật từ MetaTFT `augments_tiers`, banner xếp hạng trên thẻ lõi |
| Panel | HUD stage/HP/vàng/level/chuỗi, directive kinh tế kèm lý do bằng số, đội hình đã pin, drawer Đồ/Odds/Scout |
| Trang bị | Nhận diện túi đồ chưa gắn (mảnh/đồ/Ấn), hàng đợi đồ, badge GHÉP TRƯỚC / GẮN / ẤN BÀI |
| Xếp đội | Vẽ đè sàn 28 ô hex chỉ vị trí đặt tướng, lật gương theo đối thủ |
| Tự cập nhật | Watcher phát hiện shop đổi (dHash từng ô, poll ROI nhỏ), không cần bấm phím |
| LLM cục bộ | Qwen3 0.6B qua llama-server, hỏi sâu bằng F8, validator kiểm mọi kế hoạch |

Nguyên tắc dữ liệu: **không đọc chắc thì hiện `?`, không bịa số.**

## Yêu cầu hệ thống

- Windows 10/11
- Python **3.12** (bắt buộc — `rapidocr-onnxruntime==1.4.4` yêu cầu `<3.13`)
- TFT client Việt Nam, **1920×1080 Borderless**

## Cài đặt

```bat
git clone https://github.com/nguyenkhacvan/tft-vn-coach.git
cd tft-vn-coach
run.bat
```

Lần đầu chạy, `run.bat` tự tạo môi trường ảo, cài thư viện, đồng bộ dữ liệu
meta và chuẩn bị llama-server.

### Model LLM (tùy chọn)

Tải `tft-qwen3-0.6b-q8_0.gguf` (639.447.008 byte) từ
[Google Drive](https://drive.google.com/file/d/1hZLvtCaca-LWDrFlGi8ttO8HB1cCnWZL/view),
kiểm tra SHA-256, đặt cạnh `run.bat`:

```text
3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1
```

Không có model, ứng dụng vẫn chạy đầy đủ ở chế độ MetaTFT-only;
chỉ mất tính năng hỏi sâu F8. Chi tiết: [`model/README.md`](model/README.md).

### Chạy thủ công

```bat
py -3.12 -m pip install -r requirements.txt
py -3.12 main.py --sync    :: đồng bộ dữ liệu meta (lần đầu, cần mạng)
py -3.12 main.py --demo    :: xem demo không cần vào trận
py -3.12 main.py           :: chạy lớp phủ
```

## Sử dụng

Vào trận, lớp phủ tự xuất hiện và tự cập nhật khi shop thay đổi.

| Phím | Chức năng |
|---|---|
| `F9` | Đọc lại màn hình ngay |
| `F8` | Hỏi LLM phân tích sâu |
| `F7` | Ghim / đổi đội hình mục tiêu |
| `F6` | Ẩn / hiện lớp phủ |
| `F5` | Khóa xuyên chuột |
| `Shift+F5` | Thoát |

Panel kéo thả được, chỉnh độ mờ và tỉ lệ hiển thị ngay trên giao diện;
bố cục được ghi nhớ cho lần chạy sau. Ứng dụng tự thoát khi game đóng.

## Kiểm thử

```bat
py -3.12 main.py --sync
py -3.12 tests/test_all.py --offline
py -3.12 main.py --demo
```

Bản v1.6.5: **206/206 test PASS**, demo exit 0, độ trễ OCR+rule ~0,44s,
đầu-cuối ~0,87s (đo trên máy thật, xem báo cáo kiểm định trong `docs/`).

## Hạn chế đã biết

- Chỉ hiệu chuẩn cho 1920×1080 Borderless client VN; độ phân giải, DPI
  hoặc skin sàn khác có thể làm lệch tọa độ, nhất là lớp hex.
- OCR có thể đọc sai trong điều kiện nhiễu; trường không chắc hiện `?`.
- Chưa đọc được bàn 3D và trang bị đã gắn trên tướng.
- Số liệu contested chỉ đáng tin khi đã scout đối thủ kèm dấu thời gian.
- Dữ liệu meta phụ thuộc MetaTFT/Data Dragon theo từng patch.

## Lộ trình

Dự án đang đóng băng tính năng để chuẩn hóa vận hành theo tiêu chuẩn
phần mềm tự động công nghiệp: log có cấu trúc, watchdog tự khôi phục,
cấu hình tập trung, kiểm toàn vẹn file tải về, soak test dài hạn.
Chi tiết từng giai đoạn và cổng nghiệm thu:
[`docs/BAO-CAO-KIEM-DINH-V1.6.5-DINH-HUONG.md`](docs/BAO-CAO-KIEM-DINH-V1.6.5-DINH-HUONG.md).

## Đóng góp

Agent và lập trình viên tiếp tục phát triển: đọc [`AGENTS.md`](AGENTS.md)
trước khi sửa code. Tài liệu bàn giao chi tiết: [`AGENT.md`](AGENT.md).

## Giấy phép

[GPL-3.0](LICENSE). Dự án cá nhân, không liên kết với Riot Games.
Sử dụng overlay có thể chịu rủi ro theo chính sách nhà phát hành;
hãy cân nhắc và ưu tiên tài khoản phụ khi thử nghiệm.
