import io
import logging

logger = logging.getLogger("AudioTranscriber")

SAMPLE_RATE = 16000


def _decode_audio(audio_bytes: bytes):
    """Decode audio bytes to a mono 16 kHz float32 array.

    Done here because faster-whisper 1.2.1 calls av.open(metadata_errors=...),
    which PyAV 19 no longer accepts.
    """
    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    chunks = []
    with av.open(io.BytesIO(audio_bytes)) as container:
        for packet in container.demux(audio=0):
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:
                continue  # skip corrupt packets, keep the rest of the clip
            for frame in frames:
                chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(frame))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(None))
    return np.concatenate(chunks).astype(np.float32) / 32768.0


class AudioTranscriber:
    def __init__(self, model_size: str = "base"):
        self.model_size = model_size
        self.model = None
        self._init_failed = False

    def _load_model(self):
        from faster_whisper import WhisperModel

        options = {"device": "cpu", "compute_type": "int8"}
        logger.info(f"Loading faster-whisper model '{self.model_size}' (CPU int8)...")
        try:
            return WhisperModel(self.model_size, local_files_only=True, **options)
        except Exception as e:
            # Missing cache, or a partial one left by an interrupted download.
            logger.warning(
                f"Model '{self.model_size}' is not usable from the local cache ({e}); "
                "downloading it now. This happens once and can take several minutes..."
            )
            return WhisperModel(self.model_size, **options)

    def _ensure_model(self) -> bool:
        if self.model is not None:
            return True
        if self._init_failed:
            return False
        try:
            self.model = self._load_model()
            logger.info("faster-whisper model loaded successfully.")
            return True
        except Exception as e:
            self._init_failed = True
            logger.warning(f"faster-whisper unavailable ({e}); proceeding without audio transcript.")
            return False

    def transcribe_from_bytes(self, audio_bytes: bytes, filename: str = "audio.mp3") -> str:
        if not audio_bytes or not self._ensure_model():
            return ""
        try:
            audio = _decode_audio(audio_bytes)
            if audio.size == 0:
                logger.warning(f"No audio samples decoded from {filename}.")
                return ""
            segments, _ = self.model.transcribe(
                audio,
                language="en",
                beam_size=5,
                condition_on_previous_text=False,
            )
            return " ".join(seg.text.strip() for seg in segments if seg.text).strip()
        except Exception as e:
            logger.error(f"Audio transcription error ({filename}): {e}")
            return ""
