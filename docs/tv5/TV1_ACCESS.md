# Bàn giao AWS dev cho TV1

Long dùng tài khoản IAM `idp-tv1` để xem cấu hình và dùng hai tài khoản Cognito A/B để thử phân quyền trong Document Studio. Quân gửi hướng dẫn riêng và hai tệp đăng nhập qua kênh bảo mật.

## Chụp cấu hình

1. Đăng nhập IAM, đổi mật khẩu tạm. Chọn **Security credentials → Assign MFA device → Authenticator app**, đặt tên thiết bị `idp-tv1`, nhập hai mã liên tiếp rồi đăng nhập lại.
2. Chọn Singapore. Mở đường dẫn trực tiếp Quân gửi. Trong S3, chụp thẻ **Permissions** và **Properties**. Trong CloudFront, chụp origin S3, origin access control và behavior. Trong Cognito, chụp cấu hình user pool và app client. Trong API Gateway, chụp route, JWT authorizer và cấu hình thực thi của dev.
3. Một số trang tổng quan cần quyền liệt kê toàn tài khoản. Dùng lệnh đọc trực tiếp theo ID khi gặp lỗi ở màn hình tổng quan hoặc thẻ Objects. Policy cấp quyền đọc cấu hình cho các tài nguyên đã chỉ định, giới hạn quyền trên dữ liệu tài liệu và danh sách người dùng Cognito.
4. Khi đưa ảnh vào báo cáo, che thông tin đăng nhập, mã tài khoản, token và URL đã ký.

## Ca kiểm tra phân quyền cho mục 4.5.1

Mở hai phiên trình duyệt tách biệt, chẳng hạn cửa sổ thường và cửa sổ riêng tư. Đăng nhập A và B, mỗi phiên một tài khoản. Dùng PDF giả Quân gửi. Chọn **Hóa đơn**, ngôn ngữ **tiếng Việt** và ngày **AUTO**. Đợi hồ sơ có kết quả rồi lấy mã tài liệu từ trang chi tiết. Hóa đơn có lớp chữ để thử đường PDF_TEXT. Môi trường dev có thể gửi thư thông báo về hộp thư thử đã cấu hình.

| Ca | Thao tác | Kỳ vọng |
|---|---|---|
| Chủ sở hữu | A dùng API xem tài liệu và lấy URL bản gốc | HTTP 200 |
| Truy cập chéo | B dùng ID token còn hạn của mình để gọi GET tài liệu, GET bản gốc và POST xác nhận cho cùng mã | HTTP 404 cho mỗi yêu cầu |
| Token hết hạn | Ghi thời điểm exp của ID token A. Gọi GET bằng chính token đó trước và sau thời điểm exp, dùng yêu cầu API mới | HTTP 200 trước hạn và HTTP 401 sau hạn |
| URL hết hạn | A lấy URL bản gốc một lần. Gọi GET trước hạn và gọi lại cùng URL sau hơn 300 giây | HTTP 200 trước hạn và HTTP 403 sau hạn |

Lấy ID token từ yêu cầu Document Studio của chính phiên thử tại **Developer Tools → Network → Headers → Authorization**. Dùng yêu cầu API trực tiếp để tránh frontend tự làm mới token. Nếu cần đọc thời điểm exp, giải mã phần payload ngay trên máy, không dán token vào trang web bên ngoài. Chờ qua hạn vài giây để giảm sai lệch đồng hồ. Dùng URL đã ký do A nhận để kiểm tra TTL. Kiểm tra truy cập chéo ở endpoint cấp URL, vì URL đã ký còn hạn có thể dùng trực tiếp.

Khi lập bảng minh chứng, chỉ giữ mã phản hồi, vai trò A/B, endpoint và thời điểm. Không chụp nguyên token hoặc phần query của URL ký. Hai tài khoản A/B được tạo riêng cho lần thử, đều dùng địa chỉ giả và mật khẩu riêng. Hoàn thành bài thử rồi báo Quân để thu hồi.
