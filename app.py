import io
import math
import os
import re
import shutil
import subprocess
import textwrap
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file
from imageio_ffmpeg import get_ffmpeg_exe
from openai import OpenAI
from pydantic import BaseModel, Field


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

API_MAX_BYTES = 25 * 1024 * 1024
APP_UPLOAD_MAX_BYTES = 1024 * 1024 * 1024
SAFE_CHUNK_SECONDS = 20 * 60
SILENCE_SEARCH_SECONDS = 110
MIN_CHUNK_SECONDS = 30
REVIEW_MODEL = "gpt-5.5"
REASONING_EFFORTS = {"low", "medium", "high", "xhigh"}


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = APP_UPLOAD_MAX_BYTES


MODEL_CONFIGS = {
    "gpt-4o-transcribe": {
        "label": "GPT-4o Transcribe",
        "badge": "Best",
        "default": True,
        "max_bytes": API_MAX_BYTES,
        "supports_prompt": True,
        "supports_stream": True,
        "description": "Highest-accuracy file transcription for non-realtime workflows.",
    },
    "gpt-4o-mini-transcribe": {
        "label": "GPT-4o mini Transcribe",
        "badge": "Budget",
        "default": False,
        "max_bytes": API_MAX_BYTES,
        "supports_prompt": True,
        "supports_stream": True,
        "description": "Faster, lower-cost transcription with solid accuracy.",
    },
    "gpt-4o-transcribe-diarize": {
        "label": "GPT-4o Transcribe Diarize",
        "badge": "Speakers",
        "default": False,
        "max_bytes": API_MAX_BYTES,
        "supports_prompt": False,
        "supports_stream": True,
        "description": "Speaker-aware transcription with diarized segments.",
    },
    "whisper-1": {
        "label": "Whisper 1",
        "badge": "Legacy",
        "default": False,
        "max_bytes": API_MAX_BYTES,
        "supports_prompt": True,
        "supports_stream": False,
        "description": "Compatibility path for existing Whisper integrations.",
    },
}

SUPPORTED_EXTENSIONS = {".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".wav", ".webm"}


class ReviewCorrection(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    original: str
    correction: str
    severity: str
    kind: str


class ReviewPayload(BaseModel):
    corrections: list[ReviewCorrection]


@dataclass
class Silence:
    start: float
    end: float

    @property
    def midpoint(self) -> float:
        return (self.start + self.end) / 2


@dataclass
class Segment:
    start: float
    end: float
    path: Path
    size: int
    silence_aligned: bool

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/models")
def models():
    return jsonify({"models": MODEL_CONFIGS})


@app.post("/api/transcribe")
def transcribe():
    if "audio" not in request.files:
        return jsonify({"error": "Upload an audio file."}), 400

    audio = request.files["audio"]
    model = request.form.get("model", "gpt-4o-transcribe")
    prompt = request.form.get("prompt", "").strip()
    allow_split = request.form.get("allow_split") == "true"

    if model not in MODEL_CONFIGS:
        return jsonify({"error": "Unsupported model."}), 400

    suffix = Path(audio.filename or "").suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return jsonify({
            "error": "Unsupported format. Use mp3, mp4, mpeg, mpga, m4a, wav, or webm."
        }), 400

    request_id = uuid.uuid4().hex
    work_dir = UPLOAD_DIR / request_id
    work_dir.mkdir(parents=True, exist_ok=True)
    input_path = work_dir / f"input{suffix}"

    try:
        audio.save(input_path)
        file_size = input_path.stat().st_size
        max_bytes = MODEL_CONFIGS[model]["max_bytes"]

        if file_size > max_bytes and not allow_split:
            return jsonify({
                "code": "SPLIT_REQUIRED",
                "file_size": file_size,
                "max_bytes": max_bytes,
                "estimated_chunks": max(2, math.ceil(file_size / (max_bytes * 0.82))),
            }), 409

        if file_size <= max_bytes:
            segments = [Segment(0, 0, input_path, file_size, False)]
        else:
            segments = split_audio_safely(input_path, work_dir, max_bytes)

        transcript_parts: list[str] = []
        chunk_meta: list[dict[str, Any]] = []

        for index, segment in enumerate(segments, start=1):
            context_prompt = build_prompt_context(prompt, transcript_parts, model)
            chunk_text = transcribe_file(segment.path, model, context_prompt)
            transcript_parts.append(chunk_text.strip())
            chunk_meta.append({
                "index": index,
                "size": segment.size,
                "duration": round(segment.duration, 1) if segment.duration else None,
                "silence_aligned": segment.silence_aligned,
            })

        return jsonify({
            "text": "\n\n".join(part for part in transcript_parts if part),
            "chunks": chunk_meta,
            "model": model,
        })
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="ignore") if exc.stderr else str(exc)
        return jsonify({"error": "Audio preparation failed.", "detail": detail[-1200:]}), 500
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


@app.post("/api/review")
def review():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    reasoning_effort = data.get("reasoning_effort") or "high"

    if not text:
        return jsonify({"error": "No text to review."}), 400
    if reasoning_effort not in REASONING_EFFORTS:
        return jsonify({"error": "Unsupported reasoning level."}), 400

    try:
        parsed = review_transcript(text, reasoning_effort)
        corrections = validate_corrections(text, parsed.corrections)
        return jsonify({"corrections": corrections, "model": REVIEW_MODEL, "reasoning_effort": reasoning_effort})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/api/export")
def export_transcript():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    export_format = (data.get("format") or "txt").lower()

    if not text:
        return jsonify({"error": "No text to export."}), 400
    if export_format not in {"txt", "docx", "pdf"}:
        return jsonify({"error": "Unsupported export format."}), 400

    if export_format == "txt":
        buffer = io.BytesIO(text.encode("utf-8"))
        mimetype = "text/plain"
    elif export_format == "docx":
        buffer = build_docx(text)
        mimetype = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        buffer = build_pdf(text)
        mimetype = "application/pdf"

    buffer.seek(0)
    return send_file(
        buffer,
        mimetype=mimetype,
        as_attachment=True,
        download_name=f"transcription.{export_format}",
    )


def transcribe_file(path: Path, model: str, prompt: str | None) -> str:
    openai_client = get_openai_client()
    params: dict[str, Any] = {
        "model": model,
        "file": path.open("rb"),
        "response_format": "text",
    }

    if prompt and MODEL_CONFIGS[model]["supports_prompt"]:
        params["prompt"] = prompt

    if model == "gpt-4o-transcribe-diarize":
        params["chunking_strategy"] = "auto"

    try:
        result = openai_client.audio.transcriptions.create(**params)
    finally:
        params["file"].close()

    if isinstance(result, str):
        return result
    if hasattr(result, "text"):
        return result.text
    return str(result)


def build_prompt_context(user_prompt: str, parts: list[str], model: str) -> str | None:
    if not MODEL_CONFIGS[model]["supports_prompt"]:
        return None

    pieces = []
    if user_prompt:
        pieces.append(user_prompt)
    if parts:
        previous = "\n\n".join(parts)[-1800:]
        pieces.append(
            "Previous chunk context, used only for continuity of names, punctuation, and style:\n"
            + previous
        )
    return "\n\n".join(pieces).strip() or None


def split_audio_safely(input_path: Path, work_dir: Path, max_bytes: int) -> list[Segment]:
    ffmpeg = get_ffmpeg_exe()
    duration = probe_duration(ffmpeg, input_path)
    if duration <= 0:
        raise RuntimeError("Could not read the audio duration.")

    compressed_path = work_dir / "prepared_full.mp3"
    encode_range(ffmpeg, input_path, compressed_path, 0, duration)
    if compressed_path.stat().st_size <= max_bytes:
        return [Segment(0, duration, compressed_path, compressed_path.stat().st_size, False)]

    compressed_path.unlink(missing_ok=True)
    silences = detect_silences(ffmpeg, input_path)
    ranges = choose_ranges(duration, silences)
    segments: list[Segment] = []

    for index, (start, end, aligned) in enumerate(ranges, start=1):
        output_path = work_dir / f"chunk_{index:03d}.mp3"
        encode_range(ffmpeg, input_path, output_path, start, end)
        if output_path.stat().st_size > max_bytes:
            output_path.unlink(missing_ok=True)
            for sub_start, sub_end, sub_aligned in split_oversized_range(start, end, silences):
                sub_path = work_dir / f"chunk_{index:03d}_{len(segments) + 1:03d}.mp3"
                encode_range(ffmpeg, input_path, sub_path, sub_start, sub_end)
                if sub_path.stat().st_size > max_bytes:
                    raise RuntimeError("A chunk is still over 25 MB after splitting.")
                segments.append(Segment(sub_start, sub_end, sub_path, sub_path.stat().st_size, sub_aligned))
        else:
            segments.append(Segment(start, end, output_path, output_path.stat().st_size, aligned))

    return segments


def probe_duration(ffmpeg: str, path: Path) -> float:
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    output = proc.stderr.decode("utf-8", errors="ignore")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    if not match:
        return 0.0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def detect_silences(ffmpeg: str, path: Path) -> list[Silence]:
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "silencedetect=noise=-35dB:d=0.45",
            "-f",
            "null",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    text = proc.stderr.decode("utf-8", errors="ignore")
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9.]+)", text)]
    ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9.]+)", text)]
    return [
        Silence(start, end)
        for start, end in zip(starts, ends)
        if end > start and (end - start) >= 0.35
    ]


def choose_ranges(duration: float, silences: list[Silence]) -> list[tuple[float, float, bool]]:
    ranges: list[tuple[float, float, bool]] = []
    start = 0.0

    while duration - start > SAFE_CHUNK_SECONDS:
        desired = start + SAFE_CHUNK_SECONDS
        boundary = nearest_silence(desired, silences, start, duration)
        aligned = boundary is not None

        if boundary is None:
            boundary = desired

        boundary = max(start + MIN_CHUNK_SECONDS, min(boundary, duration))
        ranges.append((start, boundary, aligned))
        start = boundary

    ranges.append((start, duration, False))
    return ranges


def nearest_silence(
    desired: float,
    silences: list[Silence],
    start: float,
    duration: float,
) -> float | None:
    candidates = [
        silence.midpoint
        for silence in silences
        if start + MIN_CHUNK_SECONDS <= silence.midpoint <= duration - MIN_CHUNK_SECONDS
        and abs(silence.midpoint - desired) <= SILENCE_SEARCH_SECONDS
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda value: abs(value - desired))


def split_oversized_range(
    start: float,
    end: float,
    silences: list[Silence],
) -> list[tuple[float, float, bool]]:
    middle = start + ((end - start) / 2)
    boundary = nearest_silence(middle, silences, start, end)
    aligned = boundary is not None
    if boundary is None:
        boundary = middle
    return [(start, boundary, aligned), (boundary, end, aligned)]


def encode_range(ffmpeg: str, input_path: Path, output_path: Path, start: float, end: float) -> None:
    args = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-to",
        f"{end:.3f}",
        "-i",
        str(input_path),
        "-vn",
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "96k",
        str(output_path),
    ]
    subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)


def review_transcript(text: str, reasoning_effort: str) -> ReviewPayload:
    response = get_openai_client().responses.parse(
        model=REVIEW_MODEL,
        reasoning={"effort": reasoning_effort},
        text_format=ReviewPayload,
        input=[
            {
                "role": "system",
                "content": (
                    "You are an audio transcript reviewer. Find only places where the transcript is likely wrong: "
                    "confused words, names, numbers, homophones, or punctuation that changes meaning. "
                    "Do not rewrite the whole transcript. Return only targeted correction suggestions. "
                    "Severity must be green for minor issues, yellow for useful likely errors, and red for errors "
                    "that may significantly change the meaning. Use character start/end indexes on the original "
                    "text, with end exclusive. If there are no corrections, return an empty list."
                ),
            },
            {
                "role": "user",
                "content": text,
            },
        ],
    )

    parsed = getattr(response, "output_parsed", None)
    if parsed:
        return parsed

    for output in getattr(response, "output", []):
        for item in getattr(output, "content", []):
            item_parsed = getattr(item, "parsed", None)
            if item_parsed:
                return item_parsed

    raw = getattr(response, "output_text", "")
    return ReviewPayload.model_validate_json(raw)


def validate_corrections(text: str, corrections: list[ReviewCorrection]) -> list[dict[str, Any]]:
    valid: list[dict[str, Any]] = []
    occupied_until = -1

    for index, correction in enumerate(sorted(corrections, key=lambda item: (item.start, item.end)), start=1):
        start, end = correction.start, correction.end
        original = correction.original

        if start >= end or end > len(text):
            start, end = locate_original(text, original)

        if start < 0 or end <= start or end > len(text):
            continue

        if text[start:end] != original:
            found_start, found_end = locate_original(text, original)
            if found_start >= 0:
                start, end = found_start, found_end
            else:
                continue

        if start < occupied_until:
            continue

        severity = correction.severity if correction.severity in {"green", "yellow", "red"} else "yellow"
        valid.append({
            "id": f"c{index}",
            "start": start,
            "end": end,
            "original": original,
            "correction": correction.correction,
            "severity": severity,
            "kind": correction.kind[:40],
        })
        occupied_until = end

    return valid[:80]


def locate_original(text: str, original: str) -> tuple[int, int]:
    if not original:
        return -1, -1
    start = text.find(original)
    if start == -1:
        return -1, -1
    return start, start + len(original)


def build_docx(text: str) -> io.BytesIO:
    from docx import Document

    document = Document()
    document.add_heading("Transcript", level=1)

    for paragraph in text.splitlines():
        document.add_paragraph(paragraph)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer


def build_pdf(text: str) -> io.BytesIO:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    margin = 18 * mm
    y = height - margin
    line_height = 13

    pdf.setTitle("Transcript")
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(margin, y, "Transcript")
    y -= line_height * 2
    pdf.setFont("Helvetica", 10.5)

    for paragraph in text.splitlines() or [""]:
        lines = wrap_pdf_text(pdf, paragraph, width - (margin * 2))
        if not lines:
            lines = [""]

        for line in lines:
            if y < margin:
                pdf.showPage()
                pdf.setFont("Helvetica", 10.5)
                y = height - margin
            pdf.drawString(margin, y, pdf_safe_text(line))
            y -= line_height

        y -= 4

    pdf.save()
    return buffer


def wrap_pdf_text(pdf: Any, paragraph: str, max_width: float) -> list[str]:
    if not paragraph:
        return []

    rough_lines = textwrap.wrap(paragraph, width=110, break_long_words=True, replace_whitespace=False)
    final_lines: list[str] = []

    for rough_line in rough_lines:
        words = rough_line.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if pdf.stringWidth(candidate, "Helvetica", 10.5) <= max_width:
                current = candidate
            else:
                if current:
                    final_lines.append(current)
                current = word
        if current:
            final_lines.append(current)

    return final_lines


def pdf_safe_text(text: str) -> str:
    return text.encode("latin-1", errors="replace").decode("latin-1")


def get_openai_client() -> OpenAI:
    load_dotenv(BASE_DIR / ".env", override=False)
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not configured in the server environment.")
    return OpenAI()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=True)
