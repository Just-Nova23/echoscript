# Security Policy

## Reporting a Vulnerability

Please do not open public issues for security vulnerabilities.

Report suspected vulnerabilities privately to the project maintainer. Include:

- Affected version or commit.
- Steps to reproduce.
- Impact and possible mitigations.

## API Keys

EchoScript expects `OPENAI_API_KEY` to be configured on the local server. Never place API keys in browser code, screenshots, issue reports, or commits.

## Uploaded Audio

Uploaded files are temporary and should not be committed. The app sends audio and transcript text to OpenAI API endpoints to perform transcription and review. Users are responsible for ensuring they have permission to process the audio they upload.
