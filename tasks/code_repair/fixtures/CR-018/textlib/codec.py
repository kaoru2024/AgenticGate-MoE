"""UTF-8 text file helpers."""


def load_text(path):
    return path.read_bytes().decode("ascii", errors="ignore")


def save_text(path, text):
    path.write_bytes(text.encode("ascii", errors="ignore"))
