"""Unit tests for OpenRouter Speech-to-Text transcription."""

import base64
import json
import subprocess
from collections import deque
from types import SimpleNamespace

import pytest

from src import config as config_module
from src.media import transcription
from src.transcription_profile import transcription_profile


def _cfg(**overrides):
    base = dict(
        openrouter_api_key="sk-or-test",
        openrouter_stt_model="openai/whisper-large-v3-turbo",
        openrouter_stt_chunk_seconds=480,
        openrouter_stt_timeout_seconds=30,
        openrouter_stt_diarize="auto",
        transcription_language="",
        transcription_provider="openrouter",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _verbose_response(words=None, segments=None, text="", language="en", usage=None):
    payload = {"text": text}
    if words is not None:
        payload["words"] = words
    if segments is not None:
        payload["segments"] = segments
    if language:
        payload["language"] = language
    if usage is not None:
        payload["usage"] = usage
    return payload


class _FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class _FakeClient:
    calls = []
    queue = deque()
    init_kwargs = {}

    def __init__(self, headers=None, timeout=None):
        _FakeClient.init_kwargs = {"headers": headers, "timeout": timeout}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, json=None):
        _FakeClient.calls.append({"url": url, "json": json})
        if _FakeClient.queue:
            item = _FakeClient.queue.popleft()
            if isinstance(item, Exception):
                raise item
            return item
        return _FakeResponse(200, _verbose_response(text="fallback"))

    @classmethod
    def reset(cls, responses=()):
        cls.calls = []
        cls.queue = deque(responses)
        cls.init_kwargs = {}


@pytest.fixture(autouse=True)
def _reset_fake_client(monkeypatch):
    _FakeClient.reset()
    monkeypatch.setattr(transcription.httpx, "Client", _FakeClient)
    yield
    _FakeClient.reset()


def _write_audio_bytes(tmp_path):
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3fake-audio-bytes")
    return audio


def test_short_audio_single_request_and_cache(tmp_path, monkeypatch):
    audio = _write_audio_bytes(tmp_path)
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda _p: audio)
    _FakeClient.reset([_FakeResponse(200, _verbose_response(
        words=[
            {"word": "Hello", "start": 0.0, "end": 0.5, "confidence": 0.9},
            {"word": "world", "start": 0.5, "end": 1.0, "confidence": 0.8},
        ],
        segments=[{"start": 0.0, "end": 1.0, "text": "Hello world"}],
        text="Hello world",
        language="en",
        usage={"cost": 0.0001},
    ))])

    result = transcription._get_transcript_with_openrouter(audio, _cfg(transcription_language="en_us"))

    assert result == "[00:00 - 00:01] Hello world"
    assert len(_FakeClient.calls) == 1
    call = _FakeClient.calls[0]
    assert call["url"] == transcription.OPENROUTER_STT_URL
    payload = call["json"]
    assert payload["model"] == "openai/whisper-large-v3-turbo"
    assert payload["response_format"] == "verbose_json"
    assert payload["timestamp_granularities"] == ["segment", "word"]
    assert payload["language"] == "en"
    assert "diarize" not in payload
    assert payload["input_audio"]["format"] == "mp3"
    assert base64.b64decode(payload["input_audio"]["data"]) == b"ID3fake-audio-bytes"
    assert _FakeClient.init_kwargs["headers"]["Authorization"] == "Bearer sk-or-test"

    cache = json.loads(audio.with_suffix(".transcript_cache.json").read_text())
    assert [w["start"] for w in cache["words"]] == [0, 500]
    assert [w["end"] for w in cache["words"]] == [500, 1000]
    assert cache["words"][0]["text"] == "Hello"
    assert cache["utterances"][0]["text"] == "Hello world"
    assert cache["text"] == "Hello world"
    assert cache["transcription_profile"] == {
        "provider": "openrouter",
        "language": "en_us",
        "model": "openai/whisper-large-v3-turbo",
    }


def test_long_audio_chunks_are_offset_and_merged(tmp_path, monkeypatch):
    audio = tmp_path / "long.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=12", "-ac", "1", "-ar", "16000", "-b:a", "64k", str(audio)],
        check=True,
    )
    cfg = _cfg(openrouter_stt_chunk_seconds=5)
    responses = []
    for index in range(3):
        responses.append(_FakeResponse(200, _verbose_response(
            words=[{"word": f"chunk{index}", "start": 0.0, "end": 2.0}, {"word": "end", "start": 2.0, "end": 4.5}],
            segments=[{"start": 0.0, "end": 5.0, "text": f"chunk{index} end"}],
            text=f"chunk{index} end",
        )))
    _FakeClient.reset(responses)

    result = transcription._get_transcript_with_openrouter(audio, cfg)

    assert len(_FakeClient.calls) == 3
    for call in _FakeClient.calls:
        assert call["json"]["input_audio"]["format"] == "mp3"
        assert base64.b64decode(call["json"]["input_audio"]["data"]).startswith(b"ID3")
    cache = json.loads(audio.with_suffix(".transcript_cache.json").read_text())
    starts = [w["start"] for w in cache["words"]]
    assert starts == [0, 2000, 5000, 7000, 10000, 12000]
    assert [u["start"] for u in cache["utterances"]] == [0, 5000, 10000]
    assert cache["text"].startswith("chunk0 end chunk1 end chunk2 end")
    assert "[00:00 - 00:05] chunk0 end" in result


def test_retries_transient_failures_then_succeeds(tmp_path, monkeypatch):
    audio = _write_audio_bytes(tmp_path)
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda _p: audio)
    monkeypatch.setattr(transcription.time, "sleep", lambda _s: None)
    _FakeClient.reset([
        _FakeResponse(429, {"error": {"message": "rate limited"}}),
        _FakeResponse(503, {"error": {"message": "unavailable"}}),
        _FakeResponse(200, _verbose_response(text="Recovered", words=[{"word": "Recovered", "start": 0.0, "end": 1.0}])),
    ])

    result = transcription._get_transcript_with_openrouter(audio, _cfg())

    assert "Recovered" in result
    assert len(_FakeClient.calls) == 3


def test_hard_http_error_raises_with_status(tmp_path, monkeypatch):
    audio = _write_audio_bytes(tmp_path)
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda _p: audio)
    monkeypatch.setattr(transcription.time, "sleep", lambda _s: None)
    _FakeClient.reset([_FakeResponse(401, {"error": {"message": "invalid api key"}})])

    with pytest.raises(RuntimeError, match="HTTP 401"):
        transcription._get_transcript_with_openrouter(audio, _cfg())


def test_missing_api_key_raises(tmp_path):
    audio = _write_audio_bytes(tmp_path)
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        transcription._get_transcript_with_openrouter(audio, _cfg(openrouter_api_key=None))


def test_segments_only_response_synthesizes_words(tmp_path, monkeypatch):
    audio = _write_audio_bytes(tmp_path)
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda _p: audio)
    _FakeClient.reset([_FakeResponse(200, _verbose_response(
        words=[],
        segments=[{"start": 0.0, "end": 3.0, "text": "One two three"}],
        text="One two three",
    ))])

    transcription._get_transcript_with_openrouter(audio, _cfg())

    cache = json.loads(audio.with_suffix(".transcript_cache.json").read_text())
    assert [w["text"] for w in cache["words"]] == ["One", "two", "three"]
    assert cache["words"][0]["start"] == 0
    assert cache["words"][-1]["end"] == 3000


def test_diarize_is_enabled_only_for_supporting_models(tmp_path):
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"x")
    assert transcription._openrouter_stt_model_supports_diarize("elevenlabs/scribe-v2") is True
    assert transcription._openrouter_stt_model_supports_diarize("deepgram/nova-3") is True
    assert transcription._openrouter_stt_model_supports_diarize("openai/whisper-large-v3-turbo") is False

    assert "diarize" not in transcription._openrouter_stt_payload(audio, "openai/whisper-large-v3-turbo", "", False)
    assert transcription._openrouter_stt_payload(audio, "elevenlabs/scribe-v2", "", True)["diarize"] is True
    assert transcription._openrouter_stt_language("en_us") == "en"
    assert transcription._openrouter_stt_language("auto") == ""
    assert transcription._openrouter_stt_language("") == ""


def test_profile_and_config_accept_openrouter(monkeypatch):
    cfg = SimpleNamespace(
        transcription_provider="openrouter",
        openrouter_stt_model="openai/whisper-large-v3-turbo",
        transcription_language="en_us",
    )
    assert transcription_profile(cfg) == {
        "provider": "openrouter",
        "language": "en_us",
        "model": "openai/whisper-large-v3-turbo",
    }

    monkeypatch.setenv("TRANSCRIPTION_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_STT_MODEL", raising=False)
    built = config_module.Config()
    assert built.transcription_provider == "openrouter"
    assert built.openrouter_stt_model == "openai/whisper-large-v3-turbo"
    assert built.openrouter_stt_chunk_seconds == 480
