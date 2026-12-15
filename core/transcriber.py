import os
import requests

try:
    import whisper
except Exception as exc:
    whisper = None
    _WHISPER_IMPORT_ERROR = exc
else:
    _WHISPER_IMPORT_ERROR = None

try:
    from pydub import AudioSegment
except Exception as exc:
    AudioSegment = None
    _AUDIO_IMPORT_ERROR = exc
else:
    _AUDIO_IMPORT_ERROR = None

SARVAM_PIECE_SECONDS = 25
SARVAM_STT_TRANSLATE_URL = "https://api.sarvam.ai/speech-to-text-translate"

# NOTE: these are read lazily (at call time), NOT at import time. app.py / main.py
# import this module before load_dotenv() / load_secrets() run, so values read at
# import time would always miss anything stored in .env or Streamlit secrets.
def _whisper_model_name() -> str:
    # "base" keeps memory usage safe on Streamlit Cloud (~1GB RAM free tier).
    # Use WHISPER_MODEL=tiny for even lower memory, or small/medium for higher accuracy.
    return os.getenv("WHISPER_MODEL", "base")


def _sarvam_api_key():
    return os.getenv("SARVAM_API_KEY")


def _sarvam_model() -> str:
    return os.getenv("SARVAM_STT_MODEL", "saaras:v2.5")


_model = None
_model_name = None


def _require_runtime():
    if whisper is None:
        raise RuntimeError("whisper is not installed. Please install requirements first.") from _WHISPER_IMPORT_ERROR
    if AudioSegment is None:
        raise RuntimeError("pydub is not installed. Please install requirements first.") from _AUDIO_IMPORT_ERROR


def load_model():
    _require_runtime()
    global _model, _model_name
    name = _whisper_model_name()
    if _model is None or _model_name != name:
        print(f"Loading Whisper model: {name} ...")
        _model = whisper.load_model(name)
        _model_name = name
        print("Whisper model loaded.")
    return _model


def transcribe_chunk_whisper(chunk_path: str) -> str:
    model = load_model()
    result = model.transcribe(chunk_path, task="transcribe")
    return result["text"]


def _send_to_sarvam(piece_path: str) -> str:
    headers = {"api-subscription-key": _sarvam_api_key()}
    with open(piece_path, "rb") as f:
        files = {"file": (os.path.basename(piece_path), f, "audio/wav")}
        data = {"model": _sarvam_model(), "with_diarization": "false"}
        response = requests.post(
            SARVAM_STT_TRANSLATE_URL,
            headers=headers,
            files=files,
            data=data,
            timeout=120,
        )
    if not response.ok:
        print(f"\n❌ Sarvam returned {response.status_code}")
        print(f"Response body: {response.text}\n")
        response.raise_for_status()
    return response.json().get("transcript", "")


def transcribe_chunk_sarvam(chunk_path: str) -> str:
    _require_runtime()
    if not _sarvam_api_key():
        raise RuntimeError("SARVAM_API_KEY is not set in environment / .env")

    audio = AudioSegment.from_wav(chunk_path)
    piece_ms = SARVAM_PIECE_SECONDS * 1000
    full_text = ""
    total_pieces = (len(audio) + piece_ms - 1) // piece_ms

    for i, start in enumerate(range(0, len(audio), piece_ms)):
        piece = audio[start: start + piece_ms]
        piece_path = f"{chunk_path}_sv_{i}.wav"
        piece.export(piece_path, format="wav")
        try:
            print(f"  → Sarvam piece {i + 1}/{total_pieces} ...")
            full_text += _send_to_sarvam(piece_path) + " "
        finally:
            if os.path.exists(piece_path):
                os.remove(piece_path)
    return full_text.strip()


def transcribe_chunk(chunk_path: str, language: str = "english") -> str:
    if language.lower() == "hinglish":
        return transcribe_chunk_sarvam(chunk_path)
    return transcribe_chunk_whisper(chunk_path)


def transcribe_all(chunks: list, language: str = "english") -> str:
    full_transcript = ""
    engine = "Sarvam AI" if language.lower() == "hinglish" else "Whisper"
    print(f"Using {engine} for transcription.")

    for i, chunk in enumerate(chunks):
        print(f"Transcribing chunk {i + 1}/{len(chunks)}...")
        text = transcribe_chunk(chunk, language=language)
        full_transcript += text + " "

    print("Transcription complete.")
    return full_transcript.strip()
