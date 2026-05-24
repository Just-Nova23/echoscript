# Contributing

Thanks for considering a contribution to EchoScript.

## Local Setup

1. Fork and clone the repository.
2. Create a virtual environment.
3. Install dependencies with `python -m pip install -r requirements.txt`.
4. Copy `.env.example` to `.env` and set `OPENAI_API_KEY`.
5. Run `python app.py`.

## Pull Requests

- Keep changes focused and easy to review.
- Do not commit `.env`, API keys, uploaded audio, generated exports, or local dependency folders.
- Include a short description of the user-facing behavior changed.
- Run `python -m py_compile app.py` before opening a pull request.

## Style

- Keep UI copy concise and in English.
- Prefer clear, local changes over broad refactors.
- Avoid adding new runtime dependencies unless they solve a concrete problem.
