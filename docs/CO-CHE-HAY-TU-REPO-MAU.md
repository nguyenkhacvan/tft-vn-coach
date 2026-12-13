# Cơ chế hay chọn lọc từ repo mẫu cho TFT VN Coach

Chốt 13/12/2026. Chỉ lấy cơ chế giải quyết vấn đề thật của coach,
không ôm đồm. Ghi nguồn từng cơ chế trong SESSION_REPORT khi làm.

## Ưu tiên cao — làm trong v1.5.1

1. **Tier lõi thật + matcher tên mờ** (hexlens): MetaTFT augments_tiers,
   khớp tên OCR bằng 0.75 Levenshtein + 0.25 Dice, tách gốc/số La Mã,
   ngưỡng 0.48, dừng sớm 0.90, fallback mô tả khi <0.72.
2. **aHash từng ô shop** (TFT_auto_pick): hash riêng 5 ô, đổi 1 ô là
   kích hoạt đọc lại; hash cả dải sẽ sót mua lẻ.
3. **Khóa OCR chung + đồng bộ watcher** (bài học v1.5.0 + Gemini):
   watcher/F9/F8 dùng một khóa, F9 cập nhật trạng thái watcher.
4. **Nhận diện túi trang bị** (jcc_s18 item_bench): lưới 9 hàng,
   ô trống theo bão hòa, khớp icon 3 đặc trưng, ngưỡng 0.55.
5. **Vẽ đè sàn đấu** (JinChanChanTool + TFTSense): viền sáng ô đích,
   mũi tên tướng sai ô, ẩn khi giao tranh.
6. **Badge neo thẻ + tự ẩn** (hexlens/BrickComp): nhãn shop/lõi màu
   neo đúng thẻ, tier S–D, tự ẩn qua vòng.
7. **Directive kèm lý do bằng số** (smart-tft-companion/HamieXD):
   mọi khuyến nghị có lý do ngắn + số liệu, không đọc được hiện `?`.
8. **Cache atomic + seed fallback** (hexlens): ghi tmp → rename,
   mất mạng vẫn có data cũ ghi rõ ngày.
9. **Diagnostics JSON** (smart-tft-companion): xuất trạng thái đọc được
   + độ tin cậy từng trường để NyX kiểm định từ xa.

## Ưu tiên vừa — sau khi lõi ổn

10. **Đếm pool + contested** (akkaz/TFTSense/NoxuTFT): copies còn lại
    từng tướng shop, đối thủ giữ bao nhiêu carry chính, cảnh báo pivot sớm.
11. **Hàng đợi đồ pin được** (smart-tft-companion): thứ tự ghép đồ
    từ mảnh thật, pin món ưu tiên.
12. **Board theo từng level** (TFTSense/MetaTFT early comps): đội hình
    đích ở level 5/6/7/8/9 thay vì chỉ final board.
13. **Scout đối thủ + matchup kế** (MetaTFT): roster HP/comp, đối thủ
    sắp gặp, lật gương positioning theo đó.
14. **Widget độc lập + kỷ luật 1 liếc** (Amberstone): kéo/ẩn/scale từng
    khối, 1 cảnh báo nổi bật, mờ khi giao tranh, nhớ layout.
15. **Gợi ý 2–3 phương án** (NealWizard): khi hai lựa chọn sát nhau,
    hiện cả hai kèm điểm/rủi ro thay vì một verdict cứng.
16. **Hover-card dùng chung** (metaforge/TftCoaching): rê chuột lên
    tướng/đồ/lõi hiện thẻ chi tiết, tự lật vị trí tránh mép màn hình.
17. **Power score bàn** (tft-copilot): điểm sức mạnh 0–100, không scout
    được thì trả unknown, không bịa.

## Để sau / nghiên cứu riêng

18. **Overwolf GEP** (MetaTFT/Mobalytics/Amberstone): Gate 0 kiểm chứng
    client VN; sống thì thay OCR.
19. **Đọc bàn 3D + ghế từ một ảnh** (jcc_s18 board_units): thanh máu
    mint + chevron sao; chưa đọc tên tướng, cần ghép template.
20. **OP.GG MCP đối chiếu meta** (opgg-mcp): nguồn thứ hai kiểm chứng
    MetaTFT khi hai nguồn lệch nhau.
21. **Replay phân tích sau trận** (jcc-replay-analyst dHash keyframe):
    rút bài học từng vòng, không dùng trong trận.

## Không lấy
- Carousel tự động bắt đồ (rủi ro cao, lợi ích thấp).
- Đọc bộ nhớ engine cũ (conradftw/LView64 offset không port UE5).
- Panel chữ dài cần scroll khi click-through (bài học ndh0408).
- Auto-roll liên hoàn không giới hạn: auto luôn có trần hành động/vòng,
  dừng khẩn, dry-run trước.
