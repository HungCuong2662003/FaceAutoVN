"""Collect optional profile fields and generate a valid adult birth date."""

from datetime import date, timedelta
from secrets import choice, randbelow


SURNAMES = (
    "Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Phan",
    "Vũ", "Đặng", "Bùi", "Đỗ", "Hồ", "Ngô", "Dương",
)

GIVEN_NAMES_2_OR_3_WORDS = (
    # Tên 1 chữ (ghép với Họ thành 2 chữ giống luồng cũ dễ LIVE)
    "Mai", "Linh", "Thảo", "Vy", "Hân", "Ngọc", "Trang", "An", "Hương", "Nhung", "Yến", "Hà",
    # Tên đệm + Tên (ghép với Họ 1 chữ thành 3 chữ chuẩn Việt Nam)
    "Ngọc Linh", "Phương Thảo", "Minh Anh", "Khánh Vy", "Thu Trang",
    "Bảo Ngọc", "Thanh Tâm", "Quỳnh Như", "Thùy Dương", "Gia Hân",
    "Tuyết Nhi", "Mai Phương", "Kim Ngân", "Phương Anh", "Lan Anh",
)


def random_birth_date():
    start = date(1990, 1, 1)
    end = date(1999, 12, 31)  # Đảm bảo năm sinh luôn < 2000
    return start + timedelta(days=randbelow((end - start).days + 1))


def prompt_profile(input_fn=input, output_fn=print):
    import os
    if os.getenv("AUTO_PROFILE", "0") == "1":
        surname = ""
        given_name = ""
    else:
        try:
            surname = input_fn("Họ (Enter để chọn ngẫu nhiên): ").strip()
            given_name = input_fn("Tên (Enter để chọn ngẫu nhiên): ").strip()
        except EOFError:
            surname = ""
            given_name = ""

    surname = surname or choice(SURNAMES)
    given_name = given_name or choice(GIVEN_NAMES_2_OR_3_WORDS)
    birth_date = random_birth_date()
    output_fn(f"Hồ sơ lần chạy này: {surname} {given_name}, sinh {birth_date:%d/%m/%Y}")
    return surname, given_name, birth_date
