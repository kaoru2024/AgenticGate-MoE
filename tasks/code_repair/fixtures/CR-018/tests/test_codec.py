from textlib.codec import load_text, save_text


def test_loads_utf8_bytes(tmp_path):
    path = tmp_path / "note.txt"
    path.write_bytes("Grüße\n".encode("utf-8"))
    assert load_text(path) == "Grüße\n"


def test_saves_utf8_bytes(tmp_path):
    path = tmp_path / "note.txt"
    save_text(path, "Grüße")
    assert path.read_bytes() == "Grüße".encode("utf-8")


def test_round_trip(tmp_path):
    path = tmp_path / "note.txt"
    save_text(path, "naïve café")
    assert load_text(path) == "naïve café"
