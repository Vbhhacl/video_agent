
import os
import shutil
import logging

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    from pydub import AudioSegment
except ImportError:
    AudioSegment = None

try:
    from yt_dlp.networking.impersonate import ImpersonateTarget

    def _impersonate_target(name: str = "chrome"):
        try:
            return ImpersonateTarget.parse_from_str(name)
        except Exception:
            return ImpersonateTarget(name)

except ImportError:
    def _impersonate_target(name: str = "chrome"):
        return name


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# --------------------------------------------------
# YOUTUBE DOWNLOAD OPTIONS
# --------------------------------------------------

# Each retry uses a different set of YouTube player clients. Some clients work
# without the JS challenge or from IPs where the default web client is blocked.
_CLIENT_STRATEGIES = [
    None,                                  # yt-dlp defaults
    ["tv", "web_safari"],
    ["android_vr"],
    ["mweb"],
]


def _explain_download_error(exc: Exception) -> str:
    """Turn a raw yt-dlp error into advice the user can act on."""
    msg = str(exc).lower()
    if "not a bot" in msg or "sign in to confirm" in msg or "cookies" in msg:
        return (
            "YouTube blocked this server (bot check). Add a cookies.txt via the "
            "YOUTUBE_COOKIES secret / YOUTUBE_COOKIES_FILE, or upload the audio/"
            "video file directly instead."
        )
    if "javascript runtime" in msg or "js runtime" in msg or "n challenge" in msg or "signature" in msg:
        return (
            "No JavaScript runtime found for YouTube's player challenge. Install "
            "Node.js or Deno (on Streamlit Cloud add `nodejs` to packages.txt) "
            "and restart the app."
        )
    if "private video" in msg or "members-only" in msg:
        return "This video is private or members-only."
    if "confirm your age" in msg or "age-restricted" in msg or "age restricted" in msg:
        return "This video is age-restricted. Provide cookies from a logged-in account."
    if "not available in your country" in msg or "geo" in msg:
        return "This video is region-blocked for the server's location."
    if "ffmpeg" in msg or "ffprobe" in msg:
        return "ffmpeg is not installed or not on PATH (add `ffmpeg` to packages.txt)."
    return "YouTube refused or throttled the download. Try again later or upload the file."


def _build_youtube_dl_options(output_path: str, clients=None) -> dict:
    """
    Build yt-dlp options using its default YouTube
    extraction strategy and installed EJS runtime.
    """

    options = {
        "format": "bestaudio/best",
        "outtmpl": output_path,

        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }
        ],

        "quiet": False,
        "no_warnings": False,
        "noplaylist": True,

        "retries": 5,
        "fragment_retries": 5,
        "file_access_retries": 5,
        "extractor_retries": 5,

        "socket_timeout": 60,
        "ignoreerrors": False,
        "overwrites": True,
    }

    # YouTube now requires a JavaScript runtime to solve its player challenges.
    # Tell yt-dlp about every runtime that is actually installed (deno or node).
    runtimes = {
        name: {} for name in ("deno", "node", "bun") if shutil.which(name)
    }
    if runtimes:
        options["js_runtimes"] = runtimes
    else:
        logger.warning(
            "No JavaScript runtime (deno/node/bun) found; YouTube downloads "
            "will likely fail. Install Node.js (see packages.txt)."
        )
    if clients:
        options["extractor_args"] = {"youtube": {"player_client": clients}}

    # Allow yt-dlp to fetch its challenge-solver script if the bundled one is missing.
    options["remote_components"] = ["ejs:github"]

    # Cloud/datacenter IPs are often blocked by YouTube ("confirm you're not a
    # bot"). A cookies.txt exported from a logged-in browser fixes that.
    cookie_file = os.getenv("YOUTUBE_COOKIES_FILE")
    cookie_text = os.getenv("YOUTUBE_COOKIES")  # full cookies.txt contents (e.g. a secret)
    if cookie_text and not cookie_file:
        cookie_file = os.path.join(DOWNLOAD_DIR, "_cookies.txt")
        with open(cookie_file, "w") as fh:
            fh.write(cookie_text)
    if cookie_file and os.path.isfile(cookie_file):
        options["cookiefile"] = cookie_file

    return options


# --------------------------------------------------
# DOWNLOAD YOUTUBE AUDIO
# --------------------------------------------------

def download_youtube_audio(url: str) -> str:
    """
    Download YouTube audio and convert it to WAV.

    Returns:
        Path to downloaded WAV file.
    """

    if yt_dlp is None:
        raise RuntimeError(
            "yt-dlp is not installed. "
            "Add yt-dlp to requirements.txt."
        )

    output_path = os.path.join(
        DOWNLOAD_DIR,
        "%(id)s.%(ext)s"
    )

    max_attempts = len(_CLIENT_STRATEGIES)
    last_error = None

    for attempt in range(max_attempts):

        try:
            logger.info(
                "YouTube download attempt %s/%s",
                attempt + 1,
                max_attempts
            )

            clients = _CLIENT_STRATEGIES[attempt % len(_CLIENT_STRATEGIES)]
            options = _build_youtube_dl_options(output_path, clients)

            with yt_dlp.YoutubeDL(options) as ydl:

                info = ydl.extract_info(
                    url,
                    download=True
                )

                if not info:
                    raise RuntimeError(
                        "Could not retrieve YouTube video metadata."
                    )

                filename = ydl.prepare_filename(info)

                wav_path = os.path.splitext(filename)[0] + ".wav"

                if os.path.exists(wav_path):
                    logger.info("Audio downloaded: %s", wav_path)
                    return wav_path

                raise RuntimeError(
                    f"WAV file was not generated: {wav_path}"
                )

        except Exception as exc:

            last_error = exc

            logger.exception(
                "YouTube download attempt %s failed",
                attempt + 1
            )

    raise RuntimeError(
        f"YouTube audio download failed after {max_attempts} attempts. "
        f"{_explain_download_error(last_error)}\n"
        f"Technical detail: {type(last_error).__name__}: {last_error}"
    ) from last_error


# --------------------------------------------------
# CONVERT LOCAL AUDIO TO WAV
# --------------------------------------------------

def convert_to_wav(input_path: str) -> str:
    """
    Convert a local audio/video file into mono 16 kHz WAV.
    """

    if AudioSegment is None:
        raise RuntimeError(
            "pydub is not installed. Install it using requirements.txt."
        )

    if not os.path.isfile(input_path):
        raise FileNotFoundError(
            f"Input file does not exist: {input_path}"
        )

    output_path = os.path.splitext(input_path)[0] + "_converted.wav"

    try:
        audio = AudioSegment.from_file(input_path)

        audio = (
            audio
            .set_channels(1)
            .set_frame_rate(16000)
        )

        audio.export(
            output_path,
            format="wav"
        )

        logger.info("Converted audio: %s", output_path)

        return output_path

    except Exception as exc:
        raise RuntimeError(
            f"Audio conversion failed: {exc}"
        ) from exc


# --------------------------------------------------
# AUDIO CHUNKING
# --------------------------------------------------

def chunk_audio(
    wav_path: str,
    chunk_minutes: int = 10
) -> list:
    """
    Split WAV audio into smaller chunks.

    Default chunk duration: 10 minutes.
    """

    if AudioSegment is None:
        raise RuntimeError(
            "pydub is not installed."
        )

    if not os.path.isfile(wav_path):
        raise FileNotFoundError(
            f"WAV file not found: {wav_path}"
        )

    if chunk_minutes <= 0:
        raise ValueError(
            "chunk_minutes must be greater than zero."
        )

    try:
        audio = AudioSegment.from_wav(wav_path)

        chunk_ms = chunk_minutes * 60 * 1000

        chunks = []

        for i, start in enumerate(
            range(0, len(audio), chunk_ms)
        ):

            chunk = audio[
                start:start + chunk_ms
            ]

            chunk_path = f"{wav_path}_chunk_{i}.wav"

            chunk.export(
                chunk_path,
                format="wav"
            )

            chunks.append(chunk_path)

            logger.info(
                "Created audio chunk: %s",
                chunk_path
            )

        if not chunks:
            raise RuntimeError(
                "No audio chunks were generated. "
                "The input audio may be empty."
            )

        return chunks

    except Exception as exc:
        raise RuntimeError(
            f"Audio chunking failed: {exc}"
        ) from exc


# --------------------------------------------------
# MAIN INPUT PROCESSOR
# --------------------------------------------------

def process_input(source: str) -> list:
    """
    Process either a YouTube URL or local audio/video file.

    Pipeline:
        Input
          ↓
        Download / Convert
          ↓
        WAV Audio
          ↓
        Audio Chunking
          ↓
        Return chunk paths
    """

    if not source or not source.strip():
        raise ValueError(
            "Please provide a YouTube URL or local file path."
        )

    source = source.strip()

    if source.startswith(("http://", "https://")):

        logger.info("Detected YouTube URL.")

        wav_path = download_youtube_audio(source)

    else:

        logger.info("Detected local file.")

        wav_path = convert_to_wav(source)

    logger.info("Starting audio chunking.")

    chunks = chunk_audio(
        wav_path,
        chunk_minutes=10
    )

    logger.info(
        "Audio processing completed. Generated %s chunks.",
        len(chunks)
    )

    return chunks
