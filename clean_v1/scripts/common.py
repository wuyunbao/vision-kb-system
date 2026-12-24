"""Shared identifiers and file contracts."""
import csv
import hashlib
import html
import json
import unicodedata
from pathlib import Path
PROJECT = Path(__file__).resolve().parents[2]
DB = PROJECT / 'vision_db'
CONTRACT = json.loads((DB / 'contract.json').read_text())
TYPES = {f'{table}.{key}': typ for table, spec in CONTRACT.items()
         for key, typ in spec['columns'].items()}
VERSION = 'clean_v1.1'


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def ident(prefix, *parts):
    return prefix + '_' + hashlib.sha256(dump(parts).encode()).hexdigest()[:32]


def sha(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def norm(value):
    value = ''.join(c for c in html.unescape(value) if c in '\t\r\n' or unicodedata.category(c) != 'Cc')
    return ' '.join(unicodedata.normalize('NFKC', value).split())


def raw_text(value):
    return value if '\x00' not in value else value.replace('\x00', r'\u0000')


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        yield from csv.DictReader(file, strict=True)
