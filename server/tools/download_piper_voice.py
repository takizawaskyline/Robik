"""Скачивает русский голос Piper (~63 МБ) в server/models/piper/.

  python tools/download_piper_voice.py            # голос irina (женский)
  python tools/download_piper_voice.py denis      # другие русские голоса: denis, dmitri, ruslan
После скачивания, если выбран не irina, добавьте в server/.env:  PIPER_MODEL=models/piper/ru_RU-denis-medium.onnx
"""
import sys
import urllib.request
from pathlib import Path

voice = sys.argv[1] if len(sys.argv) > 1 else "irina"
name = f"ru_RU-{voice}-medium"
base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/{voice}/medium/{name}"
dest = Path(__file__).resolve().parent.parent / "models" / "piper"
dest.mkdir(parents=True, exist_ok=True)

for ext in (".onnx.json", ".onnx"):
    target = dest / (name + ext)
    if target.is_file():
        print("Уже есть:", target)
        continue
    print("Скачиваю", base + ext)

    def progress(blocks, size, total):
        if total > 0:
            sys.stdout.write(f"\r  {min(100, blocks * size * 100 // total)}%")
            sys.stdout.flush()

    try:
        urllib.request.urlretrieve(base + ext, target, progress)
    except Exception as e:
        target.unlink(missing_ok=True)
        sys.exit(f"\nНе удалось скачать ({e}). Проверьте имя голоса: irina, denis, dmitri, ruslan.")
    print()
print("Готово:", dest / (name + ".onnx"))
