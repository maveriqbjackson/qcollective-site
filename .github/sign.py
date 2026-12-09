#!/usr/bin/env python3
"""Mav's signature in every page (Dec 9, 2026).

Mav: "is there a way to add a signature to every code that we build... that way if anyone looks at the code or if there's
any question my signature is in there."

Run on every push by the Integrity list job (before the file list is built), so a new page is signed the moment it lands.
Safe to run again and again: a page that already carries the signature is left alone.

  python .github/sign.py <config.json>

config: {"lines": ["Built by ...", "..."], "author": "maveriQ B Jackson", "skip": ["archive-drop", ...],
         "humans": "text of humans.txt", "notice": "text of NOTICE"}

For each .html file that starts with <!doctype html> (case does not matter):
  - a short signed comment right after the doctype line (never before it: that would change how browsers draw the page)
  - <meta name="author" content="..."> right after <head>, if the page has no author tag
Also writes humans.txt and NOTICE at the root when they are missing or out of date.
"""
import json, os, re, subprocess, sys

MARK = 'Built by maveriQ B Jackson'

def main():
    cfg = json.load(open(sys.argv[1]))
    lines, author, skip = cfg['lines'], cfg.get('author', 'maveriQ B Jackson'), tuple(cfg.get('skip', []))
    assert MARK in lines[0], 'the first line must start the signature'
    comment = '<!--\n' + ''.join('  ' + l + '\n' for l in lines) + '-->\n'
    files = subprocess.run(['git', 'ls-files', '*.html'], capture_output=True, text=True, check=True).stdout.split()
    signed = 0
    for f in files:
        if f.startswith(skip) or not os.path.isfile(f):
            continue
        s = open(f, encoding='utf-8', errors='surrogateescape').read()
        m = re.match(r'﻿?\s*<!doctype html[^>]*>\s*?\n?', s, re.I)
        if not m:
            continue
        out = s
        if MARK not in s[:2000]:
            out = out[:m.end()] + ('' if out[:m.end()].endswith('\n') else '\n') + comment + out[m.end():]
        if not re.search(r'<meta\s+name=["\']author["\']', out[:6000], re.I):
            out = re.sub(r'(<head[^>]*>)', lambda h: h.group(1) + f'\n<meta name="author" content="{author}">', out, count=1, flags=re.I)
        if out != s:
            open(f, 'w', encoding='utf-8', errors='surrogateescape').write(out)
            signed += 1
    for name in ('humans', 'notice'):
        text = cfg.get(name)
        if not text:
            continue
        path = 'humans.txt' if name == 'humans' else 'NOTICE'
        if not os.path.exists(path) or open(path).read() != text:
            open(path, 'w').write(text)
            signed += 1
    print(f'signed {signed} file(s)')

if __name__ == '__main__':
    main()
