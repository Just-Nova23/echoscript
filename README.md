# EchoScript

EchoScript is a minimal local web app for transcribing audio with OpenAI speech-to-text models. It provides a converter-style interface: upload an audio file, choose the transcription model, transcribe, edit the result, review likely transcription mistakes, and export the final text.

Created by NovaX AI. Powered by OpenAI.

## Features

- Choose between supported OpenAI transcription models.
- Defaults to `gpt-4o-transcribe` for highest-accuracy file transcription.
- Warns before processing files larger than the 25 MB OpenAI upload limit.
- Splits large audio into smaller chunks, using silence detection to avoid cutting mid-sentence when possible.
- Passes prior transcript context into later chunks when the selected model supports prompts.
- Provides an editable transcript area.
- Reviews likely transcription mistakes with `gpt-5.5` and selectable reasoning effort.
- Presents color-coded correction suggestions that can be accepted or rejected.
- Exports transcripts as TXT, DOCX, or PDF.

## Requirements

- Python 3.11 or newer.
- An OpenAI API key.
- Internet access for OpenAI API calls.

The app uses `imageio-ffmpeg`, which downloads and uses a bundled FFmpeg binary for audio preparation.

## Quick Start

```bash
git clone https://github.com/YOUR_USERNAME/echoscript.git
cd echoscript

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

cp .env.example .env
# Edit .env and set OPENAI_API_KEY.

python app.py
```

Open `http://127.0.0.1:5000`.

If `python3 -m venv` is not available, install dependencies into a local target folder instead:

```bash
python3 -m pip install --target .deps -r requirements.txt
export PYTHONPATH="$PWD/.deps"
cp .env.example .env
python3 app.py
```

## Configuration

Create a `.env` file:

```bash
OPENAI_API_KEY=your_key_here
PORT=5000
```

Never commit `.env` or API keys.

## Supported Audio Formats

`mp3`, `mp4`, `mpeg`, `mpga`, `m4a`, `wav`, and `webm`.

## OpenAI Models

Transcription models exposed in the UI:

- `gpt-4o-transcribe`
- `gpt-4o-mini-transcribe`
- `gpt-4o-transcribe-diarize`
- `whisper-1`

Review uses `gpt-5.5` through the Responses API with a selectable `reasoning.effort`.

## Privacy and Data Handling

Uploaded files are stored temporarily under `uploads/` while a request is being processed and are deleted afterward. Audio and transcript text are sent to OpenAI API endpoints for transcription and review. Do not use this app with audio you are not authorized to process.

## Development

Run a syntax check:

```bash
python -m py_compile app.py
```

Run the server:

```bash
python app.py
```

## License

MIT. See [LICENSE](LICENSE).
