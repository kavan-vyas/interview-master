"""Background-voice gate: synthetic audio made offline with macOS `say -o` (no speaker playback, no mic).

Student = Samantha at a normal level; bystander = Daniel 12 dB and 18 dB quieter. The real Pipeline segments the
audio with Silero VAD; whisper is stubbed (returns the line's known text), so only the level gate is under test.
Run:  python3 -m pytest tests/test_bg_gate.py -q     (or python3 tests/test_bg_gate.py)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import audio  # noqa: E402
import config as C  # noqa: E402

CACHE = Path(tempfile.gettempdir()) / "im-bg-gate-test"
STUDENT_DB = -20.0


def _say(voice, text, name):
    """TTS straight to a file (say -o never plays sound), converted to 16 kHz mono."""
    CACHE.mkdir(exist_ok=True)
    wav = CACHE / f"{name}.wav"
    if not wav.exists():
        aiff = CACHE / f"{name}.aiff"
        subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)], check=True)
    with wave.open(str(wav)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768


def _speech_db(x):
    """Median dBFS of the speech blocks (same measure as the gate)."""
    n = len(x) // C.VAD_CHUNK
    d = np.array([audio.chunk_db(x[i * C.VAD_CHUNK:(i + 1) * C.VAD_CHUNK]) for i in range(n)])
    return float(np.median(d[d > d.max() - 30]))


def _at(x, db):
    return (x * 10 ** ((db - _speech_db(x)) / 20)).astype(np.float32)


def _silence(s):
    return (np.random.default_rng(int(s * 1000)).standard_normal(int(s * C.SR)) * 10 ** (-70 / 20)).astype(np.float32)


HAVE_SAY = sys.platform == "darwin" and shutil.which("say") and shutil.which("afconvert")


@unittest.skipUnless(HAVE_SAY, "needs macOS say + afconvert")
class PipelineGate(unittest.TestCase):
    """Whole segment path: Silero VAD -> per-segment median level -> gate -> segment dict."""

    @classmethod
    def setUpClass(cls):
        from silero_vad import load_silero_vad
        import torch
        cls.lines = [   # (label, voice, text, level dB relative to the student)
            ("s1", "Samantha", "So if I take n equals one, the sum is just one, which is a perfect square.", 0),
            ("s2", "Samantha", "Then for n equals two I get one plus three, so four, again a square.", 0),
            ("s3", "Samantha", "I think the pattern is that the sum of the first n odd numbers is n squared.", 0),
            ("s4", "Samantha", "To prove it I would use induction on n, adding the next odd number each time.", -2),
            ("by12", "Daniel", "Did you see the match last night? It went to penalties in the end.", -12),
            ("s5", "Samantha", "So the inductive step adds two n plus one, which completes the square.", 0),
            ("by18", "Daniel", "I'll grab us two coffees, do you want milk or sugar with yours?", -18),
            ("yes", "Samantha", "Yes.", 0),
            ("quiet", "Samantha", "And that finishes the proof, I am fairly sure.", -6),
        ]
        cls.text = {}
        parts = [_silence(1.0)]
        for label, voice, text, rel in cls.lines:
            x = _at(_say(voice, text, label), STUDENT_DB + rel)
            cls.text[text] = label
            parts += [x, _silence(2.5)]
        sig = np.concatenate(parts)

        segs, done = [], threading.Event()
        real_whisper = audio.whisper
        queue_order = [t for _, _, t, _ in cls.lines]
        audio.whisper = lambda x, prompt="": (queue_order[len(segs)] if len(segs) < len(queue_order) else "extra", 0.9)
        try:
            p = audio.Pipeline(lambda s: segs.append(s), lambda: None, lambda v: None, lambda r: None)
            p.torch, p.vad, p.solo, p._playing = torch, load_silero_vad(), True, (lambda: False)
            p.gate.on = True                     # whatever the saved setting is
            p.gate.reset()
            th = threading.Thread(target=p._run, daemon=True)
            th.start()
            for i in range(0, len(sig) - C.VAD_CHUNK, C.VAD_CHUNK):
                p.q.put(sig[i:i + C.VAD_CHUNK])
            t = time.time()
            while (not p.q.empty() or p.pending) and time.time() - t < 120:
                time.sleep(0.05)
            p._stop.set()
            p.pool.shutdown(wait=True)
        finally:
            audio.whisper = real_whisper
        cls.segs, cls.gate = segs, p.gate

    def by_label(self):
        return {self.text.get(s["text"], s["text"]): s for s in self.segs}

    def test_every_line_is_one_segment(self):
        self.assertEqual(len(self.segs), len(self.lines), [(s["text"][:20], s.get("lvl_db")) for s in self.segs])

    def test_bystanders_tagged_background(self):
        b = self.by_label()
        for lab in ("by12", "by18"):
            self.assertEqual(b[lab]["speaker"], "B", b[lab])
            self.assertTrue(b[lab].get("bg"))

    def test_student_lines_pass(self):
        b = self.by_label()
        for lab in ("s1", "s2", "s3", "s4", "s5", "quiet"):
            self.assertEqual(b[lab]["speaker"], "S", b[lab])
            self.assertFalse(b[lab].get("bg"))

    def test_loud_one_word_reply_passes(self):
        y = self.by_label()["yes"]
        self.assertLess(y["dur"], 2.5)
        self.assertEqual(y["speaker"], "S", y)

    def test_cold_start_not_gated(self):
        b = self.by_label()
        for lab in ("s1", "s2", "s3"):
            self.assertIsNone(b[lab]["ref_db"], b[lab])     # fewer than BG_MIN_SEGS: unsure, no reference yet

    def test_levels_measured(self):
        b = self.by_label()
        self.assertAlmostEqual(b["s1"]["lvl_db"], STUDENT_DB, delta=3)
        self.assertAlmostEqual(b["by12"]["ref_db"] - b["by12"]["lvl_db"], 12, delta=3)
        self.assertEqual(self.gate.n_bg, 2)


class GateRules(unittest.TestCase):
    """LevelGate on its own (no audio)."""

    def test_unsure_until_min_segs(self):
        g = audio.LevelGate(margin=9, min_segs=3)
        g.accept(-20, 1); g.accept(-20, 10)
        self.assertEqual(g.judge(-40, 30), (False, None))
        g.accept(-20, 20)
        self.assertTrue(g.judge(-40, 30)[0])

    def test_margin(self):
        g = audio.LevelGate(margin=9, min_segs=3)
        for i in range(3):
            g.accept(-20, i * 10)
        self.assertFalse(g.judge(-28.5, 100)[0])
        self.assertTrue(g.judge(-29.5, 100)[0])

    def test_switch_off(self):
        g = audio.LevelGate(margin=9, min_segs=3, on=False)
        for i in range(3):
            g.accept(-20, i * 10)
        self.assertFalse(g.judge(-45, 100)[0])

    def test_tailing_off_right_after_own_line(self):
        g = audio.LevelGate(margin=9, min_segs=3)
        for i in range(3):
            g.accept(-20, i * 10)
        self.assertFalse(g.judge(-31, 20 + C.BG_CONT_S - 0.2)[0])    # 11 dB down, straight after: still theirs
        self.assertTrue(g.judge(-31, 20 + C.BG_CONT_S + 1)[0])
        self.assertTrue(g.judge(-38, 20.5)[0])                       # 18 dB down: a bystander even if close in time

    def test_no_drift_down_to_bystanders(self):
        g = audio.LevelGate(margin=9, min_segs=3)
        for i in range(3):
            g.accept(-20, i * 10)
        for i in range(30):              # a talker 7 dB down passes the gate but must not pull the estimate down
            g.accept(-27, 100 + i * 10)
        self.assertAlmostEqual(g.ref(), -20, delta=0.01)

    def test_claim_teaches_level(self):
        g = audio.LevelGate(margin=9, min_segs=3, keep=6)
        for i in range(3):
            g.accept(-20, i * 10)
        for _ in range(4):
            g.accept(-31, force=True)    # student moved away and clicked "it was me"
        self.assertLess(g.ref(), -28)
        self.assertFalse(g.judge(-31, 500)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
