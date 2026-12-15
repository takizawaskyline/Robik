
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass


def _bool(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


BASE_DIR = Path(__file__).parent

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8765"))
DEVICE_TOKEN = os.getenv("DEVICE_TOKEN", "change-me")

GIGACHAT_CREDENTIALS = os.getenv("GIGACHAT_CREDENTIALS", "")
GIGACHAT_SCOPE = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
GIGACHAT_MODEL = os.getenv("GIGACHAT_MODEL", "GigaChat-3-Ultra")
GIGACHAT_CA_BUNDLE_FILE = Path(
    os.getenv(
        "GIGACHAT_CA_BUNDLE_FILE",
        str(BASE_DIR / "certs" / "russian_trusted_root_ca.pem")
    )
)

LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "512"))

WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE = os.getenv("WHISPER_COMPUTE", "int8")
WHISPER_THREADS = int(os.getenv("WHISPER_THREADS", "0"))

TTS_VOICE = os.getenv("TTS_VOICE", "ru-RU-SvetlanaNeural")
TTS_RATE = os.getenv("TTS_RATE", "+0%")
FFMPEG_PATH = os.getenv(
    "FFMPEG_PATH",
    r"D:\Загрузки\ffmpeg-master-latest-win64-gpl-shared\ffmpeg-master-latest-win64-gpl-shared\bin\ffmpeg.exe"
)

ASSISTANT_NAME = os.getenv("ASSISTANT_NAME", "Робик")
PERSONA_FILE = Path(os.getenv("PERSONA_FILE", str(BASE_DIR / "persona.txt")))
HISTORY_TURNS = int(os.getenv("HISTORY_TURNS", "12"))

VAD_START_TIMEOUT = float(os.getenv("VAD_START_TIMEOUT", "7.0"))
VAD_END_SILENCE = float(os.getenv("VAD_END_SILENCE", "0.7"))
VAD_MAX_UTTERANCE = float(os.getenv("VAD_MAX_UTTERANCE", "20.0"))
VAD_MIN_THRESHOLD = float(os.getenv("VAD_MIN_THRESHOLD", "500"))

WAKE_ENABLED = _bool("WAKE_ENABLED", "1")
WAKE_WORDS = [
    w.strip().lower()
    for w in os.getenv("WAKE_WORDS", "робик,рубик").split(",")
    if w.strip()
]
VOSK_MODEL_PATH = Path(
    os.getenv(
        "VOSK_MODEL_PATH",
        str(BASE_DIR / "models" / "vosk-model-small-ru-0.22")
    )
)
WAKE_PREROLL = float(os.getenv("WAKE_PREROLL", "1.0"))
WAKE_FUZZY = float(os.getenv("WAKE_FUZZY", "0.78"))
WAKE_SETTLE = float(os.getenv("WAKE_SETTLE", "0.4"))

MOCK_AI = _bool("MOCK_AI")
MOCK_TEXT = os.getenv("MOCK_TEXT", "Привет! Включи эффект северного сияния.")

SAMPLE_RATE = 16000
