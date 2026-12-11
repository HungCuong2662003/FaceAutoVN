# FaceAutoVN

Source FaceAutoVN và Portable Account Browser (PAB), tách riêng khỏi FacebookTool.

- [FaceAutoVN source và hướng dẫn](FaceAutoVN/README.md)
- [Portable Account Browser source](PortableAccountBrowser-main/README.md)
- [FacebookTool: repo riêng](https://github.com/HungCuong2662003/FacebookTool)

FaceAutoVN sử dụng LDPlayer/ADB. PAB được kèm dưới dạng source độc lập; không thay thế LDPlayer.

Giữ nguyên hai thư mục source. Không kèm profile, cookie, dữ liệu tài khoản, bản build hay API key. Giữ LICENSE và thông báo bản quyền của từng dự án.

API key trong bản xuất này được lấy từ biến môi trường `OMO_API_KEY`, không ghi trực tiếp trong source. File `.env.example` chỉ là mẫu; ứng dụng không tự tải file `.env`.
