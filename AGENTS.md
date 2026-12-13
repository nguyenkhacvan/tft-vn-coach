# AGENTS.md — hướng dẫn agent phát triển TFT VN Coach

Đọc `AGENT.md` (bàn giao chi tiết v1.6.5), `README.md` và
`docs/BAO-CAO-KIEM-DINH-V1.6.5-DINH-HUONG.md` trước khi sửa.

## Luật cứng
1. Read-only tuyệt đối: 0 SendInput/pyautogui/auto-click,
   0 OpenProcess/đọc bộ nhớ game. Chủ dự án chốt 13/12/2026
   bỏ AUTO vì rủi ro HWID Vanguard. Test khóa kiến trúc giữ nguyên.
2. Không tự ghi quyết định của chủ dự án vào tài liệu khi chưa
   được xác nhận; chỉ ghi sự thật kiểm chứng được kèm ngày.
3. Không bịa dữ liệu: không đọc được hiện `?`/unknown.
4. `SYSTEM_DECISION` trong coach.py giữ nguyên văn.
5. Python 3.12 duy nhất; file .bat ASCII + CRLF.
6. Mọi thay đổi kèm test; chạy `python tests/test_all.py --offline`
   (sync cache một lần trước) và `python main.py --demo`.
7. Đóng băng tính năng tới hết v1.6.8; làm theo lộ trình trong
   docs, mỗi phiên qua cổng nghiệm thu mới sang phiên sau.
8. Cuối phiên: zip bản mới + SESSION_REPORT riêng ngoài zip
   kèm số đo thật (CPU/RAM/độ trễ/test giải nén sạch).

## Lộ trình
v1.6.6 cầm máu, v1.6.7 log/config/mổ UI, v1.6.8 watchdog/
fail-safe/soak, v1.6.9+ tính năng người dùng. Chi tiết và cổng
đo: `docs/BAO-CAO-KIEM-DINH-V1.6.5-DINH-HUONG.md`.
Chức năng thêm: `docs/CHUC-NANG-THEO-NGUOI-DUNG.md`.
Chức năng cắt: `docs/CHUC-NANG-DU-THUA.md`.
Cơ chế repo mẫu: `docs/CO-CHE-HAY-TU-REPO-MAU.md`.
