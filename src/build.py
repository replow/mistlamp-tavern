#!/usr/bin/env python3
"""Rebuild the single-file site from the upstream base plus ordered patches.

Usage:
    python3 src/build.py          # writes ./index.html
    python3 src/build.py --check  # verify the committed index.html is up to date

Each patch file is a list of blocks:

    @@ OLD
    <exact text>
    @@ NEW
    <replacement>

Every OLD block must occur exactly once in the current text, otherwise the
build fails and reports which block did not match.
"""

import os
import re
import sys

SRC = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SRC)
BASE = os.path.join(SRC, 'base-index.html')
OUTPUT = os.path.join(ROOT, 'index.html')
PATCHES = [
    'patches/patch-innovate.txt',
    'patches/patch-editor.txt',
    'patches/patch-p2.txt',
    'patches/patch-p11.txt',
    'patches/patch-p0.txt',
    'patches/patch-nav.txt',
    'patches/patch-responsive.txt',
]

BLOCK = re.compile(r'@@ OLD\n(.*?)\n@@ NEW\n(.*?)\n(?=@@ OLD\n|\Z)', re.S)


def apply(text, patch_path):
    spec = open(os.path.join(SRC, patch_path), encoding='utf-8').read()
    pairs = [(m.group(1), m.group(2)) for m in BLOCK.finditer(spec)]
    bad = 0
    for index, (old, new) in enumerate(pairs, 1):
        count = text.count(old)
        if count != 1:
            bad += 1
            print('  %s #%d matched %d times: %r' % (patch_path, index, count, old[:70]))
            continue
        text = text.replace(old, new)
    print('%-30s %d blocks, %d failed' % (patch_path, len(pairs), bad))
    return text, bad


def build():
    text = open(BASE, encoding='utf-8').read()
    failed = 0
    for patch in PATCHES:
        text, bad = apply(text, patch)
        failed += bad
    if failed:
        sys.exit(1)
    return text


def main():
    text = build()
    if '--check' in sys.argv:
        current = open(OUTPUT, encoding='utf-8').read()
        if current == text:
            print('index.html is up to date (%d chars)' % len(text))
            return
        print('index.html is stale: rebuild needed')
        sys.exit(1)
    open(OUTPUT, 'w', encoding='utf-8').write(text)
    print('wrote index.html: %d chars' % len(text))


if __name__ == '__main__':
    main()
