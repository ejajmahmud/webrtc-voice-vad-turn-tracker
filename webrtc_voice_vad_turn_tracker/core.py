"""Full-duplex VAD turn state machine with echo suppression, barge-in windows, and monotonic turn IDs."""
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, List, Optional


class TurnTrackerError(ValueError):
    """Raised when frame timestamps, probabilities, or turn config parameters are invalid."""


@dataclass(frozen=True)
class TurnConfig:
    """Configuration for full-duplex VAD turn tracking."""

    vad_threshold: float = 0.5
    speech_start_ms: int = 40
    hangover_ms: int = 400
    barge_in_min_ms: int = 120
    echo_suppression_margin_db: float = 6.0

    def __post_init__(self) -> None:
        if not (0.0 < self.vad_threshold <= 1.0):
            raise TurnTrackerError("vad_threshold must be in (0.0, 1.0].")
        if self.speech_start_ms < 0 or self.hangover_ms < 0 or self.barge_in_min_ms < 0:
            raise TurnTrackerError("Timing windows must be non-negative.")


@dataclass(frozen=True)
class TurnEvent:
    """Turn-taking event emitted by VoiceTurnTracker."""

    seq: int
    timestamp_ms: int
    event_type: str
    turn_id: int
    confidence: float
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TurnTrackingReport:
    """Aggregate report across a voice session."""

    total_frames: int
    total_turns: int
    barge_in_count: int
    echo_suppressed_count: int
    monotonic_turn_ids: bool
    active_turn_id: int
    events: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class VoiceTurnTracker:
    """Stateful turn tracker for WebRTC full-duplex voice interactions."""

    def __init__(self, config: Optional[TurnConfig] = None) -> None:
        self.config = config or TurnConfig()
        self._last_ts: Optional[int] = None
        self._turn_id = 0
        self._seq = 0
        self._in_user_turn = False
        self._speech_onset_ts: Optional[int] = None
        self._silence_onset_ts: Optional[int] = None
        self._barge_in_onset_ts: Optional[int] = None
        self._barge_in_emitted_for_turn = False
        self._events: List[TurnEvent] = []

    @property
    def active_turn_id(self) -> int:
        return self._turn_id

    @property
    def events(self) -> List[TurnEvent]:
        return list(self._events)

    def _emit(self, ts: int, event_type: str, turn_id: int, confidence: float, detail: str) -> TurnEvent:
        self._seq += 1
        evt = TurnEvent(
            seq=self._seq,
            timestamp_ms=ts,
            event_type=event_type,
            turn_id=turn_id,
            confidence=round(confidence, 4),
            detail=detail,
        )
        self._events.append(evt)
        return evt

    def process_frame(self, frame: Dict[str, Any]) -> List[TurnEvent]:
        """Process one audio/VAD observation frame and return newly emitted events."""
        if not isinstance(frame, dict):
            raise TurnTrackerError("Frame must be a dict.")
        if "timestamp_ms" not in frame or "vad_prob" not in frame:
            raise TurnTrackerError("Frame requires 'timestamp_ms' and 'vad_prob'.")
        ts = int(frame["timestamp_ms"])
        vad_prob = float(frame["vad_prob"])
        if ts < 0:
            raise TurnTrackerError("timestamp_ms must be non-negative.")
        if self._last_ts is not None and ts <= self._last_ts:
            raise TurnTrackerError(f"Non-monotonic timestamp_ms: {ts} <= {self._last_ts}.")
        if not (0.0 <= vad_prob <= 1.0):
            raise TurnTrackerError("vad_prob must be within [0.0, 1.0].")
        self._last_ts = ts

        agent_speaking = bool(frame.get("agent_speaking", False))
        user_db = float(frame.get("user_rms_db", -20.0))
        playback_db = float(frame.get("playback_rms_db", -90.0))
        emitted: List[TurnEvent] = []

        raw_speech = vad_prob >= self.config.vad_threshold
        is_echo = (
            raw_speech
            and agent_speaking
            and playback_db > -60.0
            and user_db < (playback_db + self.config.echo_suppression_margin_db)
        )

        if is_echo:
            self._speech_onset_ts = None
            self._barge_in_onset_ts = None
            emitted.append(
                self._emit(
                    ts,
                    "ECHO_SUPPRESSED",
                    self._turn_id,
                    vad_prob,
                    f"user_db={user_db:.1f} below playback_db={playback_db:.1f}+margin",
                )
            )
            if self._in_user_turn:
                if self._silence_onset_ts is None:
                    self._silence_onset_ts = ts
                elif ts - self._silence_onset_ts >= self.config.hangover_ms:
                    self._in_user_turn = False
                    self._silence_onset_ts = None
                    emitted.append(self._emit(ts, "END_OF_TURN", self._turn_id, vad_prob, "Hangover expired during echo"))
            return emitted

        if raw_speech:
            self._silence_onset_ts = None
            if agent_speaking and not self._barge_in_emitted_for_turn:
                if self._barge_in_onset_ts is None:
                    self._barge_in_onset_ts = ts
                if ts - self._barge_in_onset_ts >= self.config.barge_in_min_ms:
                    if not self._in_user_turn:
                        self._turn_id += 1
                        self._in_user_turn = True
                    self._barge_in_emitted_for_turn = True
                    emitted.append(
                        self._emit(
                            ts,
                            "BARGE_IN",
                            self._turn_id,
                            vad_prob,
                            "User speech sustained over barge-in window; agent cancelled",
                        )
                    )
                    return emitted

            if not self._in_user_turn and not agent_speaking:
                if self._speech_onset_ts is None:
                    self._speech_onset_ts = ts
                if ts - self._speech_onset_ts >= self.config.speech_start_ms:
                    self._turn_id += 1
                    self._in_user_turn = True
                    self._barge_in_emitted_for_turn = False
                    emitted.append(
                        self._emit(ts, "SPEECH_START", self._turn_id, vad_prob, "VAD speech onset confirmed")
                    )
        else:
            self._speech_onset_ts = None
            self._barge_in_onset_ts = None
            if not agent_speaking:
                self._barge_in_emitted_for_turn = False
            if self._in_user_turn:
                if self._silence_onset_ts is None:
                    self._silence_onset_ts = ts
                elif ts - self._silence_onset_ts >= self.config.hangover_ms:
                    self._in_user_turn = False
                    self._silence_onset_ts = None
                    self._barge_in_emitted_for_turn = False
                    emitted.append(
                        self._emit(ts, "END_OF_TURN", self._turn_id, vad_prob, "VAD hangover silence completed")
                    )

        return emitted

    def process_frames(self, frames: Iterable[Dict[str, Any]]) -> List[TurnEvent]:
        """Process a sequence of frames and return all emitted events."""
        out: List[TurnEvent] = []
        for frame in frames:
            out.extend(self.process_frame(frame))
        return out


def track_voice_turns(payload: Dict[str, Any]) -> TurnTrackingReport:
    """Process a JSON voice session payload and return TurnTrackingReport."""
    if not isinstance(payload, dict):
        raise TurnTrackerError("Payload must be a JSON object.")
    cfg_raw = payload.get("config", {})
    if not isinstance(cfg_raw, dict):
        raise TurnTrackerError("Config must be a dict.")
    config = TurnConfig(**cfg_raw)
    frames = payload.get("frames", [])
    if not isinstance(frames, list):
        raise TurnTrackerError("Payload 'frames' must be a list.")

    tracker = VoiceTurnTracker(config=config)
    events = tracker.process_frames(frames)
    turn_ids = [e.turn_id for e in events]
    monotonic = all(turn_ids[i] <= turn_ids[i + 1] for i in range(len(turn_ids) - 1))
    return TurnTrackingReport(
        total_frames=len(frames),
        total_turns=tracker.active_turn_id,
        barge_in_count=sum(1 for e in events if e.event_type == "BARGE_IN"),
        echo_suppressed_count=sum(1 for e in events if e.event_type == "ECHO_SUPPRESSED"),
        monotonic_turn_ids=monotonic,
        active_turn_id=tracker.active_turn_id,
        events=[e.to_dict() for e in events],
    )
