import subprocess
from pathlib import Path
import shutil
import sys
import argparse
import os
import time
from datetime import datetime, timedelta


class ProgressTracker:
    """Track progress with time estimation for console output."""
    
    def __init__(self, task_name: str, total_steps: int = 100):
        self.task_name = task_name
        self.total_steps = total_steps
        self.current_step = 0
        self.start_time = time.time()
        self.last_update = self.start_time
    
    def update(self, step: int, message: str = ""):
        """Update progress and print with time estimation."""
        self.current_step = step
        elapsed = time.time() - self.start_time
        
        if step > 0:
            estimated_total = (elapsed / step) * self.total_steps
            remaining = estimated_total - elapsed
            eta = self._format_time(remaining)
            elapsed_str = self._format_time(elapsed)
            percent = (step / self.total_steps) * 100
            
            status = f"[{self.task_name}] {percent:.1f}% | Elapsed: {elapsed_str} | ETA: {eta}"
            if message:
                status += f" | {message}"
            print(status)
        else:
            print(f"[{self.task_name}] Starting... | {message}")
    
    def complete(self, message: str = "Done"):
        """Mark task as complete."""
        elapsed = time.time() - self.start_time
        elapsed_str = self._format_time(elapsed)
        print(f"[{self.task_name}] ✓ Complete in {elapsed_str} | {message}")
    
    def _format_time(self, seconds: float) -> str:
        """Format seconds into human readable string."""
        if seconds < 60:
            return f"{seconds:.1f}s"
        elif seconds < 3600:
            mins = int(seconds // 60)
            secs = int(seconds % 60)
            return f"{mins}m {secs}s"
        else:
            hours = int(seconds // 3600)
            mins = int((seconds % 3600) // 60)
            return f"{hours}h {mins}m"


def _check_ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg not found in PATH. Please install ffmpeg and add it to PATH.")


def extract_audio_from_video(video_path: str | Path, out_mp3: str | Path | None = None) -> Path:
    """Extract audio (mp3) from a video using ffmpeg.

    Returns Path to the created mp3 file.
    """
    _check_ffmpeg()
    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    if out_mp3 is None:
        out_path = video_path.with_suffix('.mp3')
    else:
        out_path = Path(out_mp3)

    cmd = [
        'ffmpeg', '-y', '-i', str(video_path), '-vn', '-acodec', 'mp3', str(out_path)
    ]
    subprocess.run(cmd, check=True)
    return out_path


def clean_audio(in_mp3: str | Path, out_mp3: str | Path | None = None) -> Path:
    """Run a simple denoise filter (afftdn) using ffmpeg and return cleaned file path."""
    _check_ffmpeg()
    in_mp3 = Path(in_mp3)
    if not in_mp3.exists():
        raise FileNotFoundError(f"Input audio not found: {in_mp3}")

    if out_mp3 is None:
        out_path = in_mp3.with_name(in_mp3.stem + '_cleaned.mp3')
    else:
        out_path = Path(out_mp3)

    cmd = [
        'ffmpeg', '-y', '-i', str(in_mp3), '-af', 'afftdn', str(out_path)
    ]
    subprocess.run(cmd, check=True)
    return out_path


def transcribe_whisper(audio_path: str | Path, model_name: str = 'large-v3-turbo', device: str | None = None) -> str:
    """Transcribe audio using OpenAI Whisper (python package).

    - `model_name` accepts names like 'tiny', 'base', 'small', 'medium', 'large', 'turbo', 'large-v3-turbo' depending on installed whisper.
    - `device`: 'cuda' or 'cpu' or None (auto-detect)
    
    Uses the cached model from ensure_model_loaded() if available.
    """
    audio_path = Path(audio_path)
    tracker = ProgressTracker("TRANSCRIBE", 100)
    tracker.update(0, f"Starting transcription: {audio_path.name}")
    
    # Use the cached model loader to avoid re-downloading
    tracker.update(10, "Loading/checking model...")
    model = ensure_model_loaded(model_name, device)
    
    tracker.update(30, f"Transcribing audio file ({audio_path.stat().st_size / 1024 / 1024:.1f} MB)...")
    
    # perform transcription
    transcribe_start = time.time()
    result = model.transcribe(str(audio_path), language=None)
    transcribe_time = time.time() - transcribe_start
    
    tracker.update(90, f"Processing results (transcription took {transcribe_time:.1f}s)...")
    
    # result.get('text') may be None or non-str, ensure we always return a str
    text = None
    if isinstance(result, dict):
        text = result.get('text')
    if text is None:
        # fallback to string representation
        text = result if isinstance(result, str) else str(result)
    
    word_count = len(str(text).split())
    tracker.complete(f"Transcribed {word_count} words")
    return str(text)


# Simple module-level cache for loaded whisper models so we don't reload/download them
_WHISPER_MODEL_CACHE: dict = {}

# Default model directory relative to this file
_DEFAULT_MODEL_DIR = Path(__file__).parent / "models"

# Map of model aliases to local filenames (without .pt extension)
_MODEL_FILE_MAPPING = {
    'large-v3-turbo': 'large-v3-turbo',
    'turbo': 'large-v3-turbo',  # 'turbo' is an alias for large-v3-turbo
    'large-v3': 'large-v3',
    'large-v2': 'large-v2',
    'large': 'large',
    'medium': 'medium',
    'small': 'small',
    'base': 'base',
    'tiny': 'tiny',
}

def _find_local_model(model_name: str) -> Path | None:
    """Try to find a locally downloaded model file.
    
    Searches in:
    1. Environment variable WHISPER_MODEL_PATH (exact path)
    2. Environment variable WHISPER_LOCAL_MODEL_PATH (exact path)
    3. ./models/ directory relative to this script
    4. Whisper's default cache directory (~/.cache/whisper/)
    
    Returns the Path if found, None otherwise.
    """
    # Check environment variables first
    for env_var in ['WHISPER_MODEL_PATH', 'WHISPER_LOCAL_MODEL_PATH']:
        env_path = os.environ.get(env_var)
        if env_path:
            p = Path(env_path)
            if p.exists():
                print(f"[INFO] Found model via {env_var}: {p}")
                return p
    
    # Get the actual filename from mapping (handle aliases like 'turbo' -> 'large-v3-turbo')
    actual_model_name = _MODEL_FILE_MAPPING.get(model_name, model_name)
    
    # Check local models directory
    local_model_path = _DEFAULT_MODEL_DIR / f"{actual_model_name}.pt"
    if local_model_path.exists():
        print(f"[INFO] Found local model: {local_model_path}")
        return local_model_path
    
    # Also check for the exact model_name (in case it's not in the mapping)
    if model_name != actual_model_name:
        alt_path = _DEFAULT_MODEL_DIR / f"{model_name}.pt"
        if alt_path.exists():
            print(f"[INFO] Found local model: {alt_path}")
            return alt_path
    
    # Check whisper's default cache directory
    whisper_cache = Path.home() / ".cache" / "whisper"
    if whisper_cache.exists():
        # Whisper saves models with names like "large-v3-turbo.pt"
        cached_model = whisper_cache / f"{actual_model_name}.pt"
        if cached_model.exists():
            print(f"[INFO] Found cached model: {cached_model}")
            return cached_model
        # Also check for exact model name
        if model_name != actual_model_name:
            alt_cached = whisper_cache / f"{model_name}.pt"
            if alt_cached.exists():
                print(f"[INFO] Found cached model: {alt_cached}")
                return alt_cached
    
    return None


def ensure_model_loaded(model_name: str = 'large-v3-turbo', device: str | None = None):
    """Ensure the requested whisper model is loaded and cached.

    Call this at server startup to download/load models once instead of per-request.
    Returns the loaded model instance.
    
    The function will first look for local model files before downloading:
    1. Environment variable WHISPER_MODEL_PATH or WHISPER_LOCAL_MODEL_PATH
    2. ./models/<model_name>.pt directory
    3. Whisper's cache directory (~/.cache/whisper/)
    """
    tracker = ProgressTracker("MODEL LOAD", 100)
    tracker.update(0, f"Initializing model '{model_name}'...")
    
    try:
        import whisper
    except Exception as e:
        raise RuntimeError("Whisper library is not installed. Install with `pip install -U openai-whisper` or the git repo.") from e

    tracker.update(10, "Whisper library imported")

    # auto-detect device if not provided
    if device is None:
        try:
            import torch
            device_to_use = 'cuda' if torch.cuda.is_available() else 'cpu'
        except Exception:
            device_to_use = 'cpu'
    else:
        device_to_use = device

    tracker.update(15, f"Using device: {device_to_use}")

    key = f"{model_name}:{device_to_use}"
    if key in _WHISPER_MODEL_CACHE:
        tracker.complete(f"Using cached model: {key}")
        return _WHISPER_MODEL_CACHE[key]

    # Try to find a local model file first to avoid downloading
    tracker.update(20, "Searching for local model file...")
    local_model_path = _find_local_model(model_name)
    
    if local_model_path:
        try:
            tracker.update(30, f"Found local model: {local_model_path}")
            tracker.update(40, "Loading model into memory...")
            # Load from local file path
            try:
                model = whisper.load_model(str(local_model_path), device=device_to_use)
            except TypeError:
                model = whisper.load_model(str(local_model_path))
                try:
                    model.to(device_to_use)
                except Exception:
                    pass
            tracker.update(90, "Moving model to device...")
            _WHISPER_MODEL_CACHE[key] = model
            tracker.complete(f"Model loaded from {local_model_path}")
            return model
        except Exception as e:
            print(f"[WARN] Failed to load local whisper model at {local_model_path}: {e}")
            tracker.update(25, "Local load failed, will download...")

    # No local model found or loading failed, download from remote
    tracker.update(30, f"No local model found, downloading '{model_name}'...")
    print(f"[INFO] ⬇️  Downloading model '{model_name}' (~1.5GB) - this may take several minutes...")
    try:
        # Some whisper forks accept device parameter
        try:
            model = whisper.load_model(model_name, device=device_to_use)
        except TypeError:
            model = whisper.load_model(model_name)
            try:
                model.to(device_to_use)
            except Exception:
                pass
        _WHISPER_MODEL_CACHE[key] = model
        tracker.complete(f"Model downloaded and loaded")
        return model
    except Exception as e:
        raise RuntimeError(f"Failed to load whisper model '{model_name}': {e}") from e


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Extract, clean and transcribe audio using Whisper')
    parser.add_argument('--video', '-v', help='Path to input video (optional)')
    parser.add_argument('--audio', '-a', help='Path to input audio (mp3/wav). If provided, video is ignored')
    parser.add_argument('--clean', action='store_true', help='Apply ffmpeg afftdn cleaning')
    parser.add_argument('--model', default='turbo', help='Whisper model name (default: turbo)')
    parser.add_argument('--device', default=None, help="Device to use: 'cuda' or 'cpu' (auto if omitted)")
    args = parser.parse_args()

    try:
        if args.audio:
            audio_path = Path(args.audio)
        elif args.video:
            audio_path = extract_audio_from_video(args.video)
        else:
            print('Either --audio or --video must be provided', file=sys.stderr)
            sys.exit(2)

        if args.clean:
            audio_path = clean_audio(audio_path)

        print(f"Using audio: {audio_path}")
        text = transcribe_whisper(audio_path, model_name=args.model, device=args.device)
        print('\n----- TRANSCRIPTION -----\n')
        print(text)
    except subprocess.CalledProcessError as e:
        print('ffmpeg failed:', e, file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print('Error:', e, file=sys.stderr)
        sys.exit(1)
