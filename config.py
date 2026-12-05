"""All tunables in one place. Override any with env vars (IM_<NAME>)."""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CARTS = ROOT / "cartridges"
SESSIONS = ROOT / "sessions"
MODELS = ROOT / "models"
SANDBOX = ROOT / ".claude_sandbox"  # empty cwd for `claude -p` -> no project context loaded


def _env(name, default, cast=str):
    v = os.environ.get("IM_" + name)
    return cast(v) if v is not None else default


def _claude_bin():
    if os.environ.get("CLAUDE_BIN"):
        return os.environ["CLAUDE_BIN"]
    stable = Path.home() / "bin" / "claude-stable"
    return str(stable) if stable.exists() else (shutil.which("claude") or "claude")


CLAUDE_BIN = _claude_bin()
GATE_MODEL = _env("GATE_MODEL", "haiku")
WRITER_MODEL = _env("WRITER_MODEL", "sonnet")
GATE_TIMEOUT = _env("GATE_TIMEOUT", 25.0, float)
WRITER_TIMEOUT = _env("WRITER_TIMEOUT", 60.0, float)
# wrap-up: at WRAP_MIN elapsed (pauses never count) he concludes, asks for a summary + a reflection, then ends;
# WRAP_CAP_MIN later it ends by itself whatever happened
WRAP_MIN = _env("WRAP_MIN", 40.0, float)
WRAP_CAP_MIN = _env("WRAP_CAP_MIN", 6.0, float)

PORT = int(os.environ.get("IM_PORT") or os.environ.get("PORT") or 8000)   # IM_PORT (PORT accepted too); ci.sh uses the same
WHISPER_URL = _env("WHISPER_URL", "http://127.0.0.1:8080/inference")

# optional: your own interview date (YYYY-MM-DD, optionally "YYYY-MM-DD HH:MM"); empty = no countdown shown.
# Set it with the IM_INTERVIEW_DATE environment variable. Never commit a personal date here.
def _local_setting(k):
    """settings.json next to this file (gitignored): per-user values that must never be pushed."""
    try:
        import json
        return json.loads((Path(__file__).parent / "settings.json").read_text()).get(k, "")
    except Exception:
        return ""


INTERVIEW_DATE = _env("INTERVIEW_DATE", "") or _local_setting("interview_date")

# audio
SR = 16000
VAD_CHUNK = 512            # silero needs 512 samples @16k
VAD_THRESH = _env("VAD_THRESH", 0.5, float)
END_SILENCE_S = _env("END_SILENCE_S", 0.9, float)   # longer chunks = whisper gets context, fewer garbled fragments
MIN_SPEECH_S = _env("MIN_SPEECH_S", 0.4, float)
MAX_SEG_S = _env("MAX_SEG_S", 20.0, float)
ENROL_S = _env("ENROL_S", 10.0, float)
SPK_THRESH = _env("SPK_THRESH", 0.30, float)
SPK_MARGIN = _env("SPK_MARGIN", 0.05, float)
SPK_ADAPT = _env("SPK_ADAPT", 0.55, float)   # >= this: update voice print
# background-voice gate: a segment whose median voiced level is BG_MARGIN_DB below the student's running level
# is tagged "background" (kept, shown dimmed, not sent to the professor). Never gates on length.
BG_MARGIN_DB = _env("BG_MARGIN_DB", 9.0, float)
BG_MIN_SEGS = _env("BG_MIN_SEGS", 3, int)        # fewer accepted segments than this: level unsure, no gating
BG_KEEP = _env("BG_KEEP", 12, int)               # rolling median over this many recent accepted segments
BG_CONT_S = _env("BG_CONT_S", 1.5, float)        # starts this soon after the student's line and < BG_CONT_DB down:
BG_CONT_DB = _env("BG_CONT_DB", 15.0, float)     #   the student tailing off, not a bystander

# rules
HOLD_S = _env("HOLD_S", 45, int)           # error hold, 30..60
SILENCE_STEPS = (20, 45, 90)               # think-aloud, hint rung 1, simpler case
FAST_STAGE_S = _env("FAST_STAGE_S", 150, int)
STUCK_S = 90
WRITER_WINDOW_S = 90                       # transcript fed to writer
