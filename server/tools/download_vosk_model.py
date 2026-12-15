"""Скачивает маленькую русскую модель Vosk (~45 МБ) в server/models/ — нужна для слова активации.

  python tools/download_vosk_model.py
"""
import sys
import urllib.request
import zipfile
from pathlib import Path

NAME = "vosk-model-small-ru-0.22"
URL = f"https://alphacephei.com/vosk/models/{NAME}.zip"
DEST = Path(__file__).resolve().parent.parent / "models"


def main():
    DEST.mkdir(exist_ok=True)
    target = DEST / NAME
    if target.is_dir():
        print("Модель уже скачана:", target)
        return
    archive = DEST / f"{NAME}.zip"
    print("Скачиваю", URL)

    def progress(blocks, size, total):
        if total > 0:
            sys.stdout.write(f"\r  {min(100, blocks * size * 100 // total)}%")
            sys.stdout.flush()

    urllib.request.urlretrieve(URL, archive, progress)
    print("\nРаспаковка...")
    with zipfile.ZipFile(archive) as z:
        z.extractall(DEST)
    archive.unlink()
    print("Готово:", target)


if __name__ == "__main__":
    main()
