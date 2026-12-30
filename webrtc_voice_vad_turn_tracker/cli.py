"""CLI entrypoint for webrtc-voice-vad-turn-tracker."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import TurnTrackerError, track_voice_turns


def _demo_payload() -> Dict[str, Any]:
    return {
        "config": {
            "vad_threshold": 0.55,
            "speech_start_ms": 40,
            "hangover_ms": 200,
            "barge_in_min_ms": 100,
            "echo_suppression_margin_db": 6.0,
        },
        "frames": [
            {"timestamp_ms": 20, "vad_prob": 0.85, "user_rms_db": -25.0, "playback_rms_db": -20.0, "agent_speaking": True},
            {"timestamp_ms": 100, "vad_prob": 0.9, "user_rms_db": -12.0, "playback_rms_db": -24.0, "agent_speaking": True},
            {"timestamp_ms": 220, "vad_prob": 0.92, "user_rms_db": -11.0, "playback_rms_db": -24.0, "agent_speaking": True},
            {"timestamp_ms": 300, "vad_prob": 0.1, "user_rms_db": -55.0, "playback_rms_db": -90.0, "agent_speaking": False},
            {"timestamp_ms": 520, "vad_prob": 0.08, "user_rms_db": -58.0, "playback_rms_db": -90.0, "agent_speaking": False},
        ],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="webrtc-voice-vad-turn-tracker",
        description="Track full-duplex WebRTC voice VAD turn transitions, echo suppression, and barge-in.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in voice turn tracking demo")
    parser.add_argument("--input", type=str, help="Path to JSON voice frames payload")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.demo:
        report = track_voice_turns(_demo_payload())
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(
                f"frames={report.total_frames} turns={report.total_turns} "
                f"barge_ins={report.barge_in_count} echo_suppressed={report.echo_suppressed_count}"
            )
        return 0

    if not args.input:
        parser.error("Provide --input <path> or --demo")

    try:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        report = track_voice_turns(payload)
    except (OSError, json.JSONDecodeError, TypeError, ValueError, TurnTrackerError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(
            f"frames={report.total_frames} turns={report.total_turns} "
            f"barge_ins={report.barge_in_count} echo_suppressed={report.echo_suppressed_count}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
