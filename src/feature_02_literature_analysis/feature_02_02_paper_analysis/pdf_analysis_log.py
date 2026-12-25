"""Per-paper diagnostics for a PDF analysis attempt."""
from datetime import datetime, timedelta, timezone
import os
import re


_LOCAL_ZONE = timezone(timedelta(hours=8))
_URL = re.compile(r'[a-z][a-z0-9+.-]*://[^\s\]>"\']+', re.I)
_CREDENTIAL = re.compile(r'(?i)\bBearer\s+\S+|\b(?:api[-_ ]?key|token|password|secret)\s*[:=]\s*\S+')


def log_path(root, batch, paper):
    if not re.fullmatch(r'[0-9a-f]{32}', batch) or not re.fullmatch(r'[1-9]|10', str(paper)):
        raise ValueError('解析日志编号无效。')
    return root / 'data' / 'pdf_analysis_logs' / batch / f'pdf-{paper}.log'


def _redact(value):
    text = ' '.join(str(value).split())
    for key, secret in os.environ.items():
        if len(secret) >= 8 and key.upper().endswith(('_KEY', '_TOKEN', '_SECRET', '_PASSWORD')):
            text = text.replace(secret, '[已隐藏]')
    return _CREDENTIAL.sub('[凭证已隐藏]', _URL.sub('[地址已隐藏]', text))[:2000]


class PdfAnalysisLog:
    def __init__(self, root, batch, paper):
        self.path = log_path(root, batch, paper)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, level, stage, message, error=None):
        details = [_redact(message)]
        for _ in range(3):
            if error is None:
                break
            details.append(f'{type(error).__name__}: {_redact(error)}')
            error = error.__cause__
        timestamp = datetime.now(_LOCAL_ZONE).isoformat(timespec='seconds')
        with self.path.open('a', encoding='utf-8') as file:
            file.write(f'{timestamp} [{level}] [{stage}] ' + ' | '.join(details) + '\n')
