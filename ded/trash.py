"""Deleted lines and blocks, kept until the editor is closed."""

import re

MAX_ITEMS = 100
MAX_CHARS = 5000000


class Trash:
    def __init__(self):
        self.items = []         # newest first: (text, kind, where); kind: lines, block, column

    def add(self, text, kind, where):
        if not text.strip():
            return
        self.items = [e for e in self.items if e[:2] != (text, kind)]
        self.items.insert(0, (text, kind, where))
        del self.items[MAX_ITEMS:]
        size = 0
        for i, e in enumerate(self.items):
            size += len(e[0])
            if size > MAX_CHARS and i:
                del self.items[i:]
                break

    @staticmethod
    def label(item):
        """(where it was, start of the text, number of lines)."""
        text, _kind, where = item
        m = re.search(r"\S.*", text)
        return where, m.group(0)[:200].replace("\t", " "), text.count("\n") + 1
