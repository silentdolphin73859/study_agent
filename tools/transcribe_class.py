"""Local-only draft transcript with timestamps. No model download or online API."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

RATE = 16000
REVISION = "sensevoice-int8-zh-vad1"
MODEL_FILES = ("model.int8.onnx", "tokens.txt", "silero_vad.onnx")


def dump(path, obj):
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
    os.replace(tmp, path)


def fingerprint(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def audio(path):
    import av
    import numpy as np
    # Restrict the demuxer to a file object. Never resolve remote playlist references.
    with path.open("rb") as f, av.open(f, options={"protocol_whitelist": "file"}) as source:
        if not source.streams.audio:
            raise ValueError("未找到声音轨道。")
        stream = source.streams.audio[0]
        expected = float(stream.duration * stream.time_base) if stream.duration else 0
        if expected > 3*3600:
            raise ValueError("录音超过三小时，请先按课次拆分。")
        decoded = 0
        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        frames = []
        for frame in source.decode(stream):
            for out in resampler.resample(frame):
                decoded += out.samples
                if decoded > RATE*3*3600:
                    raise ValueError("录音超过三小时，请先按课次拆分。")
                frames.append(out.to_ndarray().reshape(-1))
        for tail in resampler.resample(None):
            frames.append(tail.to_ndarray().reshape(-1))
        if not frames:
            raise ValueError("录音解码为空。")
        samples = np.concatenate(frames)
    if expected > 0 and abs(expected - len(samples) / RATE) > max(3, expected * .01):
        raise ValueError("录音解码时间轴和原文件时长不符，请先检查原件。")
    return samples


def pieces(samples, model):
    import sherpa_onnx as sherpa
    conf = sherpa.VadModelConfig()
    conf.silero_vad.model = str(model / "silero_vad.onnx")
    conf.silero_vad.threshold = 0.38
    conf.silero_vad.min_speech_duration = 0.22
    conf.silero_vad.min_silence_duration = .50
    conf.silero_vad.max_speech_duration = 18
    conf.sample_rate = RATE
    conf.num_threads = 1
    vad = sherpa.VoiceActivityDetector(conf, buffer_size_in_seconds=80)
    spans = []
    quantum = conf.silero_vad.window_size * 16
    for i in range(0, len(samples) + quantum, quantum):
        if i >= len(samples):
            vad.flush()
        else:
            vad.accept_waveform(samples[i:i + quantum])
        while not vad.empty():
            seg = vad.front
            st, end = max(0, seg.start), min(seg.start + len(seg.samples), len(samples))
            vad.pop()
            if end > st:
                spans.append((st, end))
    # Use short pauses as boundaries, but preserve the sum of actual VAD seconds.
    merged = []
    for st, end in spans:
        if merged and st - merged[-1][1] <= RATE * .95 and end - merged[-1][0] < RATE * 16:
            merged[-1][2] += max(0, end - max(st, merged[-1][1]))
            merged[-1][1] = end
        else:
            merged.append([st, end, end - st])
    return merged


def run(source, folder, model, threads=3, max_seconds=None):
    import sherpa_onnx as sherpa
    import numpy as np
    start = time.monotonic()
    if source.suffix.lower() not in {".wav", ".m4a", ".mp3", ".flac", ".ogg", ".aac"}:
        raise ValueError("请使用本地声音文件。")
    folder.mkdir(parents=True, exist_ok=True)
    digest = fingerprint(source)
    variant = (str(max_seconds) if max_seconds else "full")
    file = folder / f"{digest[:24]}-{variant}.json"
    models = {n: fingerprint(model / n) for n in MODEL_FILES}
    old = {}
    if file.is_file():
        old = json.loads(file.read_text(encoding="utf8"))
        if old.get("sha256") != digest or old.get("engine") != REVISION or old.get("models") != models:
            old = {}
        if old.get("complete"):
            print("已命中完整转写缓存", file.name, flush=True)
            return file
    samples = audio(source)
    if max_seconds:
        samples = samples[:int(RATE * max_seconds)]
    duration = len(samples) / RATE
    peak = float(np.max(np.abs(samples)))
    rms = float(np.mean(samples ** 2) ** .5)
    if rms < 1e-5:
        raise ValueError("录音接近静音，无法分析。")
    # A bounded, constant gain improves faint far-field recordings without time warping.
    gain = min(4., max(1., .035 / rms))
    samples = np.clip(samples * gain, -1, 1).astype(np.float32)
    spans = pieces(samples, model)
    entries = old.get("segments", [])
    if any(i >= len(spans) or round(spans[i][0] / RATE, 3) != row.get("start")
           for i, row in enumerate(entries)):
        entries = []
    result = {"engine": REVISION, "sha256": digest, "models": models, "file": source.name,
              "duration": round(duration, 3), "gain": round(gain, 3), "peak": round(peak, 4),
              "rms": round(rms, 6), "speech": round(sum(x[2] for x in spans) / RATE, 3),
              "count": len(spans), "segments": entries, "complete": False}
    dump(file, result)
    print("语音检测", source.name, round(duration, 1), "s", result["speech"], len(spans),
          "segments", "resume", len(entries), flush=True)
    if not spans:
        raise ValueError("没有检测到语音，不能用此录音计分。")
    recognizer = sherpa.OfflineRecognizer.from_sense_voice(
        model=str(model / "model.int8.onnx"), tokens=str(model / "tokens.txt"),
        language="zh", use_itn=True, num_threads=threads)
    for i in range(len(entries), len(spans)):
        st, end, voiced = spans[i]
        chunk = samples[max(0, st - 2400):min(len(samples), end + 2400)]
        s = recognizer.create_stream()
        s.accept_waveform(RATE, chunk)
        recognizer.decode_stream(s)
        text = s.result.text.strip()
        entries.append({"start": round(st / RATE, 3), "end": round(end / RATE, 3),
                        "speech": round(voiced / RATE, 3), "text": text})
        if i == 1 or not ((i + 1) % 15):
            result["elapsed"] = round(time.monotonic() - start + old.get("elapsed", 0), 2)
            dump(file, result)
            print("识别进度", i + 1, "/", len(spans), "用时", result["elapsed"], "s", flush=True)
    result["elapsed"] = round(time.monotonic() - start + old.get("elapsed", 0), 2)
    result["complete"] = True
    dump(file, result)
    print("完成", file.name, result["elapsed"], "s", flush=True)
    return file


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", nargs="+", type=Path)
    ap.add_argument("--dependencies", type=Path)
    ap.add_argument("--models", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--threads", type=int, default=3, choices=range(1, 9))
    ap.add_argument("--seconds", type=int, default=None)
    args = ap.parse_args()
    if args.dependencies:
        sys.path.insert(0, str(args.dependencies.resolve()))
    failed = 0
    for f in args.source:
        try:
            run(f, args.out, args.models, args.threads, args.seconds)
        except Exception as exc:
            print("录音处理失败", f.name, type(exc).__name__, str(exc)[:160], file=sys.stderr)
            failed += 1
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
