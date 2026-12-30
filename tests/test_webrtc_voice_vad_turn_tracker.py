import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from webrtc_voice_vad_turn_tracker import (
    TurnConfig,
    TurnTrackerError,
    VoiceTurnTracker,
    track_voice_turns,
)
from webrtc_voice_vad_turn_tracker.cli import main


class TestWebrtcVoiceVadTurnTracker(unittest.TestCase):
    def test_normal_speech_start_and_hangover_end(self):
        tracker = VoiceTurnTracker(TurnConfig(vad_threshold=0.5, speech_start_ms=40, hangover_ms=200))
        events = tracker.process_frames(
            [
                {"timestamp_ms": 0, "vad_prob": 0.8},
                {"timestamp_ms": 40, "vad_prob": 0.85},
                {"timestamp_ms": 100, "vad_prob": 0.1},
                {"timestamp_ms": 300, "vad_prob": 0.1},
            ]
        )
        self.assertEqual([e.event_type for e in events], ["SPEECH_START", "END_OF_TURN"])
        self.assertEqual(events[0].turn_id, 1)
        self.assertEqual(events[1].turn_id, 1)

    def test_echo_suppression_prevents_false_barge_in(self):
        tracker = VoiceTurnTracker(TurnConfig(barge_in_min_ms=40, echo_suppression_margin_db=6.0))
        events = tracker.process_frames(
            [
                {"timestamp_ms": 0, "vad_prob": 0.9, "user_rms_db": -22.0, "playback_rms_db": -20.0, "agent_speaking": True},
                {"timestamp_ms": 60, "vad_prob": 0.9, "user_rms_db": -21.0, "playback_rms_db": -20.0, "agent_speaking": True},
            ]
        )
        self.assertTrue(all(e.event_type == "ECHO_SUPPRESSED" for e in events))
        self.assertEqual(tracker.active_turn_id, 0)

    def test_barge_in_triggers_after_sustain_window(self):
        tracker = VoiceTurnTracker(TurnConfig(barge_in_min_ms=100, echo_suppression_margin_db=6.0))
        events = tracker.process_frames(
            [
                {"timestamp_ms": 100, "vad_prob": 0.9, "user_rms_db": -10.0, "playback_rms_db": -25.0, "agent_speaking": True},
                {"timestamp_ms": 200, "vad_prob": 0.95, "user_rms_db": -10.0, "playback_rms_db": -25.0, "agent_speaking": True},
            ]
        )
        self.assertEqual([e.event_type for e in events], ["BARGE_IN"])
        self.assertEqual(events[0].turn_id, 1)

    def test_monotonic_turn_ids_across_multiple_turns(self):
        rep = track_voice_turns(
            {
                "config": {"speech_start_ms": 20, "hangover_ms": 100},
                "frames": [
                    {"timestamp_ms": 0, "vad_prob": 0.9},
                    {"timestamp_ms": 20, "vad_prob": 0.9},
                    {"timestamp_ms": 40, "vad_prob": 0.1},
                    {"timestamp_ms": 140, "vad_prob": 0.1},
                    {"timestamp_ms": 200, "vad_prob": 0.9},
                    {"timestamp_ms": 220, "vad_prob": 0.9},
                ],
            }
        )
        self.assertTrue(rep.monotonic_turn_ids)
        self.assertEqual(rep.total_turns, 2)

    def test_invalid_timestamps_and_config_raise(self):
        with self.assertRaises(TurnTrackerError):
            TurnConfig(vad_threshold=1.5)
        tracker = VoiceTurnTracker()
        tracker.process_frame({"timestamp_ms": 100, "vad_prob": 0.2})
        with self.assertRaises(TurnTrackerError):
            tracker.process_frame({"timestamp_ms": 100, "vad_prob": 0.2})

    def test_cli_demo_and_input(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo", "--json"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["barge_in_count"], 1)
        self.assertEqual(out["echo_suppressed_count"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "voice.json"
            p.write_text(json.dumps({"frames": [{"timestamp_ms": 10, "vad_prob": 0.1}]}), encoding="utf-8")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = main(["--input", str(p), "--json"])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(buf2.getvalue())["total_frames"], 1)
