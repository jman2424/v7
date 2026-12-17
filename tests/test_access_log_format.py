"""Exercise the real production access log format without logging inbound headers."""
import logging
from pathlib import Path
import runpy
import sys

from app.logging_setup import SafeFormatter


def test_access_record_preserves_header_lookup_and_fallback():
    if sys.platform == 'win32':
        # Gunicorn imports Unix-only fcntl. Exercise its lookup contract here and real atoms in CI.
        class SafeAtoms(dict):
            def __getitem__(self, key):
                return self.get(key.lower() if key.startswith('{') else key, '-')
    else:
        from gunicorn.glogging import SafeAtoms

    template = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'gunicorn.conf.py'))['access_log_format']
    formatter = SafeFormatter('%(message)s')
    for rid in ('trace-123', None):
        atoms = SafeAtoms({'t':'now', 'm':'GET', 'U':'/ready', 's':'200', 'b':'15', 'L':'0.001',
                           '{authorization}i':'private-header', 'q':'?token=private-query'})
        if rid:
            atoms['{x-request-id}o'] = rid
        record = logging.LogRecord('gunicorn.access', logging.INFO, '', 1, template, (atoms,), None)
        assert formatter.format(record) == 'now GET /ready 200 15 0.001 rid=' + (rid or '-')
        assert record.args is atoms


def test_mapping_exception_is_redacted_without_mutating_other_handlers():
    exc = ValueError('private detail')
    args = {'failure':exc}
    record = logging.LogRecord('app', logging.ERROR, '', 1, '%(failure)s', (args,), None)
    assert SafeFormatter('%(message)s').format(record) == 'ValueError'
    assert args['failure'] is exc
