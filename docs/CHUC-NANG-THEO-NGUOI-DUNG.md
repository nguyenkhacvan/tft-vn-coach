# Chức năng theo nhu cầu người dùng TFT VN Coach

13/12/2026. Góc nhìn người chơi trong trận thật: tay bận, mắt bận,
mỗi vòng chuẩn bị chỉ vài chục giây, quyết định sai vì thiếu
thông tin đúng lúc chứ không thiếu kiến thức.

## Nỗi đau thật trong trận → chức năng

### 1. "Tôi đang thắng hay thua bàn này?" — đọc kết quả vòng trước
Người chơi cần biết thua vì thiếu sát thương, tank chết sớm hay
carry bị sốc. Coach ghi HP mất mỗi vòng, chuỗi thắng/thua, và
cảnh báo khi HP tụt nhanh hơn nhịp stage: "2 vòng nữa chết nếu
không roll". Dữ liệu đã có HP/stage, chỉ thêm lịch sử vòng.

### 2. "Roll hay giữ tiền?" — đồng hồ kinh tế theo vòng
Directive econ đã có nhưng cần gắn thời điểm: đếm ngược tới vòng
roll chuẩn (3-2, 4-1, 4-2), vàng dự kiến khi tới mốc nếu giữ,
lãi mất nếu roll sớm. Một dòng: "Giữ tới 4-1: dự kiến 62 vàng".

### 3. "Tướng này có nên bắt không?" — giá trị bắt lẻ
Ngoài comp chính: tướng 4-5 vàng mạnh flex, cặp đôi chờ lên 2 sao,
tướng giữ đồ hộ carry. Badge GIỮ HỘ / FLEX trên shop kèm lý do,
tránh bỏ qua tướng mạnh chỉ vì không thuộc bài.

### 4. "Đồ này ghép hay chờ?" — quyết định slam đồ
Hàng đợi đồ đã có; thêm verdict slam: ghép ngay giữ máu hay chờ
mảnh chuẩn, dựa HP/chuỗi thua và độ chênh sức mạnh món đồ.
Badge GHÉP NGAY khi HP thấp, CHỜ khi đang thắng chuỗi.

### 5. "Đối thủ sắp gặp đánh thế nào?" — scout một chạm
Tab scout đã có; thêm phím scout nhanh vòng qua 7 nhà, ghi comp/
carry/HP từng nhà kèm dấu thời gian, dự đoán đối thủ kế theo
vòng loại trừ, lật gương positioning theo nhà đó.

### 6. "Tôi sắp chết, cứu thế nào?" — chế độ khẩn cấp
HP dưới ngưỡng: panel chuyển đỏ, chỉ hiện 3 việc cứu mạng theo
thứ tự: roll xuống mốc vàng nào, ghép đồ nào, xếp tank đâu.
Tắt mọi thông tin phụ. Đây là lúc người chơi hoảng nhất.

### 7. "Level này cần đội hình gì?" — board theo level
Board đích từng level 5/6/7/8/9 với tướng thay thế khi chưa có
carry, thay vì chỉ final board xa vời.

### 8. Sau trận: "Tôi sai ở đâu?" — tổng kết 60 giây
Cuối trận xuất thẻ tổng kết: vòng pivot, vòng roll, đồ ghép trễ,
HP mất lớn nhất vòng nào, 3 bài học cho trận sau. Lưu lịch sử
10 trận gần nhất xem xu hướng. Người chơi tiến bộ nhờ vòng này.

### 9. Trước trận: chọn bài theo lõi/đồ đầu
Màn lõi 2-1: gợi ý 2-3 hướng comp theo lõi + đồ đang có + tướng
đã bắt, kèm độ khó và điều kiện pivot. Giảm tê liệt lựa chọn.

### 10. Học trong lúc chơi: giải thích 1 câu
Mỗi directive có nút "vì sao" hiện 1 câu số liệu. Người mới học
luật chơi, người cũ tắt đi. Không giảng dài trong trận.

## Tiện ích vận hành người dùng cần
- Hồ sơ cài đặt theo người: độ chi tiết gợi ý (mới/trung/cao),
  tắt từng lớp, phím tắt tùy chỉnh, nhớ theo tài khoản máy.
- Chế độ tập: trận thường/bot hiện gợi ý đầy đủ, rank hiện gọn.
- Âm thanh cảnh báo nhẹ khi lõi/shop quan trọng, tắt mặc định.
- Tự nhận diện patch mới, báo data cũ rõ ràng, một nút cập nhật.
- Xuất/nhập cấu hình, sao lưu layout.

## Thứ tự làm
Sau cổng vận hành v1.6.6–1.6.8: 1+2+6 trước (rẻ, dữ liệu đã có,
cứu trận thật), rồi 3+4+9, rồi 5+7, cuối 8+10.
Mỗi chức năng: 1 liếc hiểu, tắt được, không đọc được hiện ?,
kèm test và số đo như chuẩn nhà máy đã chốt.
