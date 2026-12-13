# TFT VN Coach

![Version](https://img.shields.io/badge/version-1.6.5-blue)
![Platform](https://img.shields.io/badge/platform-Windows-lightgrey)
![License](https://img.shields.io/badge/license-GPL--3.0-green)
![Python](https://img.shields.io/badge/python-3.12-yellow)

**Trợ lý lớp phủ thông minh dành riêng cho Đấu Trường Chân Lý client Việt Nam**

[Tài liệu](docs/) · [Lịch sử phiên bản](docs/CHANGELOG.md) · [Giấy phép](LICENSE)

---

> Nếu dự án hữu ích, hãy cho một Star. Báo lỗi hoặc đề xuất tính năng qua
> [Issues](https://github.com/nguyenkhacvan/tft-vn-coach/issues).

## Giới thiệu

TFT VN Coach là công cụ hỗ trợ dựa trên nhận diện hình ảnh. Ứng dụng đọc
shop, lõi, túi trang bị và chỉ số trận đấu bằng OCR kết hợp template
matching, đối chiếu dữ liệu meta MetaTFT Set 19, rồi hiển thị gợi ý tiếng
Việt ngay trên màn hình game — để bạn tập trung vào xây dựng đội hình và
quản lý kinh tế thay vì ghi nhớ bảng meta.

### Nguyên lý hoạt động

```text
Màn hình game → Chụp vùng quan tâm → OCR + khớp mẫu → Đối chiếu meta
→ Xếp hạng gợi ý → Vẽ lớp phủ (badge / panel / sàn hex)
```

Ứng dụng **chỉ đọc màn hình**: không đọc bộ nhớ game, không tự bấm
phím/chuột, không tự mua/roll/queue. Mọi quyết định vẫn là của người chơi.

### Kịch bản sử dụng

- ✅ **Leo rank theo đội hình meta**: ghim đội hình mục tiêu, badge shop
  chỉ rõ tướng lõi/thuộc bài cần bắt.
- ✅ **Chọn lõi có căn cứ**: tier thật từ MetaTFT hiện ngay trên thẻ lõi.
- ✅ **Quản lý trang bị**: nhận diện mảnh đồ chưa gắn, hàng đợi ghép đồ
  theo carry.
- ✅ **Xếp đội chuẩn vị trí**: lớp vẽ đè 28 ô hex chỉ ô đặt từng tướng,
  lật gương theo đối thủ.

---

## Tính năng

### Gợi ý shop theo thời gian thực

- Badge màu neo đúng 5 ô shop: **LÕI / THUỘC BÀI / BỎ / GIỮ MÁU**
- Đếm pool còn lại của từng tướng, cảnh báo tranh bài
- Watcher tự phát hiện shop thay đổi, không cần bấm phím

### Xếp hạng lõi

- Tier S–D thật từ MetaTFT `augments_tiers`, không suy đoán
- Đánh dấu lõi hợp đội hình đã ghim và Ấn đang giữ
- Matcher tên mờ chịu được lỗi OCR tiếng Việt

### Panel huấn luyện

- HUD: stage, HP, vàng, level, chuỗi thắng/thua
- Directive kinh tế kèm lý do bằng số: roll, giữ tiền hay lên cấp
- Drawer Đồ / Odds / Scout, kéo thả và ghi nhớ bố cục

### Nhận diện túi trang bị

- Đọc mảnh đồ, đồ hoàn chỉnh và Ấn chưa gắn ở cột trái
- Hàng đợi đồ từ mảnh thật đang có, badge **GHÉP TRƯỚC / GẮN / ẤN BÀI**
- Không đọc chắc thì hiện `?`, không bịa dữ liệu

### Vẽ đè sàn đấu

- Vòng hex phát sáng trên 28 ô sàn, nhãn tướng đích theo đội hình
- Mũi tên cho tướng đang sai vị trí, lật gương theo đối thủ sắp gặp
- Tự ẩn khi giao tranh, xuyên chuột, không che thao tác

### LLM cục bộ

- Qwen3 0.6B chạy local qua llama-server, hỏi sâu bằng `F8`
- Ngoài đường nóng: không làm chậm gợi ý shop
- Validator kiểm mọi kế hoạch trước khi hiển thị

---

## Bắt đầu nhanh

### Yêu cầu hệ thống

| Hạng mục | Tối thiểu | Khuyến nghị |
|---|---|---|
| Hệ điều hành | Windows 10 64-bit | Windows 10/11 64-bit |
| Python | 3.12 | 3.12 |
| RAM | 4 GB | 8 GB |
| Dung lượng trống | 1 GB | 2 GB (gồm model LLM) |
| Màn hình game | 1920×1080 Borderless | 1920×1080 Borderless |

> Python phải là **3.12**: `rapidocr-onnxruntime==1.4.4` yêu cầu `<3.13`.

### Tải và cài đặt

**Cách 1: Từ GitHub (khuyến nghị)**

1. Vào trang [Releases](https://github.com/nguyenkhacvan/tft-vn-coach/releases)
2. Tải mã nguồn bản mới nhất và model `tft-qwen3-0.6b-q8_0.gguf` ở mục Assets
3. Giải nén, đặt file model cạnh `run.bat`

**Cách 2: Clone bằng Git**

```bat
git clone https://github.com/nguyenkhacvan/tft-vn-coach.git
cd tft-vn-coach
run.bat
```

Kiểm tra toàn vẹn model bằng SHA-256:

```text
3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1
```

> Không có model, ứng dụng vẫn chạy đầy đủ ở chế độ MetaTFT-only;
> chỉ mất tính năng hỏi sâu `F8`. Chi tiết: [`model/README.md`](model/README.md).

### Lần đầu sử dụng

1. Đặt TFT ở chế độ **1920×1080 Borderless**, client Việt Nam
2. Chạy `run.bat` — lần đầu tự tạo môi trường, cài thư viện,
   đồng bộ dữ liệu meta và chuẩn bị llama-server
3. Vào trận: lớp phủ tự xuất hiện và tự cập nhật khi shop đổi
4. Ghim đội hình bằng `F7`, kéo panel tới vị trí thoải mái

| Phím | Chức năng |
|---|---|
| `F9` | Đọc lại màn hình ngay |
| `F8` | Hỏi LLM phân tích sâu |
| `F7` | Ghim / đổi đội hình mục tiêu |
| `F6` | Ẩn / hiện lớp phủ |
| `F5` | Khóa xuyên chuột |
| `Shift+F5` | Thoát |

---

## Tài liệu

- [Báo cáo kiểm định và định hướng phát triển](docs/BAO-CAO-KIEM-DINH-V1.6.5-DINH-HUONG.md)
- [Chức năng theo nhu cầu người dùng](docs/CHUC-NANG-THEO-NGUOI-DUNG.md)
- [Chức năng dư thừa cần cắt](docs/CHUC-NANG-DU-THUA.md)
- [Cơ chế hay từ repo mẫu](docs/CO-CHE-HAY-TU-REPO-MAU.md)
- [Lịch sử phiên bản](docs/CHANGELOG.md)
- [Hướng dẫn cho agent phát triển tiếp](AGENTS.md)

## Kiểm thử

```bat
py -3.12 main.py --sync
py -3.12 tests/test_all.py --offline
py -3.12 main.py --demo
```

Bản v1.6.5: **206/206 test PASS**, demo exit 0, độ trễ OCR+rule ~0,44s,
đầu-cuối ~0,87s.

---

## Câu hỏi thường gặp

### Q: Phần mềm có tự chơi, tự mua tướng, tự roll không?

A: Không. TFT VN Coach chỉ đọc màn hình và gợi ý. Chủ dự án đã chốt
read-only ngày 13/12/2026 vì rủi ro HWID Vanguard; quyết định và thao
tác trong trận hoàn toàn là của bạn.

### Q: Độ chính xác OCR thế nào?

A: Shop, lõi và túi trang bị được khớp bằng nhiều đặc trưng và kiểm
chứng trên ảnh trận thật. Trường nào không đọc chắc sẽ hiện `?` thay vì
đoán. Độ phân giải/DPI khác 1920×1080 Borderless có thể làm lệch tọa độ.

### Q: Có hỗ trợ điện thoại hoặc giả lập không?

A: Không. Chỉ Windows với client TFT Việt Nam.

### Q: Không tải model LLM có dùng được không?

A: Được. Mọi gợi ý shop/lõi/đồ/xếp đội chạy bằng rule + MetaTFT;
model chỉ phục vụ phân tích sâu khi bấm `F8`.

### Q: Dữ liệu meta lấy từ đâu, có cập nhật theo patch không?

A: MetaTFT và Data Dragon, đồng bộ bằng `main.py --sync`, cache cục bộ
có seed dự phòng khi mất mạng.

---

## Báo lỗi và liên hệ

- [Gửi Issue](https://github.com/nguyenkhacvan/tft-vn-coach/issues)
  kèm phiên bản, ảnh chụp màn hình và bước tái hiện

## Công nghệ

- **Ngôn ngữ**: Python 3.12
- **OCR**: RapidOCR (ONNX Runtime)
- **Xử lý ảnh**: NumPy, Pillow, MSS
- **Giao diện**: PySide6 (lớp phủ xuyên chuột, loại trừ khỏi capture)
- **LLM**: Qwen3 0.6B GGUF qua llama-server, chạy hoàn toàn cục bộ
- **Dữ liệu**: MetaTFT API, Data Dragon

## Lộ trình

Đóng băng tính năng, chuẩn hóa vận hành theo tiêu chuẩn phần mềm tự động
công nghiệp — log có cấu trúc, watchdog tự khôi phục, cấu hình tập trung,
soak test dài hạn — trước khi thêm tính năng người dùng mới.
Chi tiết: [báo cáo kiểm định](docs/BAO-CAO-KIEM-DINH-V1.6.5-DINH-HUONG.md).

---

## Star History

Nếu dự án giúp ích cho bạn, hãy cho một Star!

[![Star History Chart](https://api.star-history.com/svg?repos=nguyenkhacvan/tft-vn-coach&type=Date)](https://star-history.com/#nguyenkhacvan/tft-vn-coach&Date)

---

Dự án cá nhân, giấy phép [GPL-3.0](LICENSE), không liên kết với Riot Games.
Sử dụng overlay có thể chịu rủi ro theo chính sách nhà phát hành;
hãy cân nhắc và ưu tiên tài khoản phụ khi thử nghiệm.
