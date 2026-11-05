"""Redact diagnostics at the output boundary, including exception messages."""
import os
import re
import sys


def redact(value):
    text = str(value)
    for name in ('HF_TOKEN','GEMINI_API_KEY','ACENEWS_IMAGE_API_TOKEN','FIREBASE_SERVICE_ACCOUNT_JSON'):
        secret = os.getenv(name)
        if secret: text = text.replace(secret, '[REDACTED]')
    text = re.sub(r'-----BEGIN PRIVATE KEY-----.*?-----END PRIVATE KEY-----', '[REDACTED PRIVATE KEY]', text, flags=re.S)
    text = re.sub(r'\b(?:hf_[A-Za-z0-9]{15,}|AIza[A-Za-z0-9_-]{25,})', '[REDACTED]', text)
    return re.sub(r'(?i)([?&](?:key|token|api_key)=)[^&\s]+', r'\1[REDACTED]', text)


class RedactedStream:
    def __init__(self, stream): self.stream = stream
    def write(self, value): return self.stream.write(redact(value))
    def flush(self): self.stream.flush()
    def __getattr__(self, name): return getattr(self.stream, name)


def install_redaction():
    sys.stdout = RedactedStream(sys.stdout)
    sys.stderr = RedactedStream(sys.stderr)
