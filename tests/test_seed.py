import csv

import bcrypt

from scripts import seed_from_excel


def test_generated_passwords_are_random_and_not_derived_from_shop_name():
    username, pwd1 = seed_from_excel.generate_shop_credentials("Pakka Adda")
    _, pwd2 = seed_from_excel.generate_shop_credentials("Pakka Adda")

    assert username == "pakkaadda"
    assert pwd1 != pwd2
    assert username not in pwd1
    assert len(pwd1) >= 16


def test_hash_password_uses_default_bcrypt_cost():
    hashed = seed_from_excel.hash_password("s3cret-value")

    assert bcrypt.checkpw(b"s3cret-value", hashed.encode())
    assert hashed.split("$")[2] == "12"


def test_credentials_are_written_to_csv_not_printed(tmp_path, monkeypatch, capsys):
    target = tmp_path / "vendor_credentials.csv"
    monkeypatch.setattr(seed_from_excel, "CREDENTIALS_FILE", str(target))

    path = seed_from_excel.write_credentials_file({"Pakka Adda": ("pakkaadda", "pw-123")})

    rows = list(csv.reader(open(path, encoding="utf-8")))
    assert rows == [["shop", "username", "password"], ["Pakka Adda", "pakkaadda", "pw-123"]]
    assert "pw-123" not in capsys.readouterr().out
