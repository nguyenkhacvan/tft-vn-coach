# Chức năng dư thừa trong TFT VN Coach v1.6.5

13/12/2026. Tiêu chí: người chơi trong trận có dùng không,
dữ liệu có thật không, chi phí bảo trì có xứng không.

## Cắt hẳn
1. **Tab Log AI** (dòng suy luận Rule + LLM trong drawer): người
   chơi không đọc log lúc đang đánh; gỡ rối đã có diagnostics.
2. **Tài liệu q11/q12 trong zip chạy**: nghiên cứu cũ, không ai
   mở trong trận, làm gói thiếu gọn.
3. **Giao diện Tk đầy đủ song song PySide6**: viết lặp mọi tính
   năng 2 lần; Tk chỉ giữ hộp báo lỗi khẩn dưới 80 dòng.
4. **README 116KB + AGENT.md 47KB trong gói chạy**: tách tài liệu
   phát triển khỏi bản người dùng; bản chạy chỉ hướng dẫn ngắn.

## Tắt mặc định / khóa sau cờ
5. **Contested khi chưa scout**: không nhìn thấy 7 bàn đối thủ
   thì số contested là ước lượng thiếu căn cứ; chỉ hiện khi có
   dữ liệu scout kèm dấu thời gian.
6. **Vẽ đè sàn 28 hex luôn hiện**: dễ lệch phối cảnh/skin/DPI,
   rối mắt khi kéo tướng, là nguyên nhân phình hàm UI; chỉ hiện
   khi giữ phím soi vị trí, thả ra biến mất.
7. **--classic và --allow-remote-server**: giữ opt-in mặc định
   tắt, không quảng bá trong hướng dẫn người dùng.
8. **Âm thanh/pulse/cảnh báo phụ**: một cảnh báo nổi bật mỗi lúc,
   còn lại tắt mặc định.

## Gộp lại
9. **Drawer 6 tab** (Board/Đồ/Odds/Lõi/Scout/Log): gộp Odds vào
   directive econ, Lõi vào banner lõi, bỏ Log; còn 3 tab.
10. **Hai đường gợi ý Rule + LLM F8 chồng nhau**: LLM chỉ khi
    người chơi bấm hỏi sâu, không hiện song song gây hai verdict.
11. **Capture chẩn đoán tự chụp + diagnostics rời**: gộp thành
    một phím xuất hộp đen diag zip duy nhất.

## Giữ nguyên, không dư
Badge shop/lõi, panel HUD/econ/comp, hàng đợi đồ, item_bench,
pool copies của chính mình, pill/health, trust stamp, validator,
cache atomic, single-instance, GameExitMonitor.
