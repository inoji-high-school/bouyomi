"""Aho-Corasick over original character offsets, followed by layer arbitration."""

import re
from collections import deque
from dataclasses import dataclass

# Fold ASCII widths only for the Latin headwords that allow them. In particular
# the leading ＝ of a group name is distinct from =.
WIDTHS = str.maketrans(
    {
        chr(i + 0xFEE0): chr(i)
        for i in range(33, 127)
        if chr(i).isalnum() or chr(i) in "_-"
    }
)
LATIN = re.compile(r"[≠≒＝=]?[A-Za-z][A-Za-z0-9_-]*")


@dataclass(frozen=True)
class Term:
    string: str
    offset: int
    key: str
    layer: int
    lastgroup = "term"

    def group(self):
        return self.string[self.offset : self.end()]

    def start(self):
        return self.offset

    def end(self):
        return self.offset + len(self.key)


class Matcher:
    def __init__(self, layers, special, word_char, boundaries):
        self.boundaries = boundaries
        self.special = special
        self.word_char = re.compile(word_char).fullmatch
        self.edges = [{}]
        self.outputs = [[]]
        for layer, words in enumerate(layers):
            for word in words:
                node = 0
                for c in word.translate(WIDTHS):
                    if c not in self.edges[node]:
                        self.edges[node][c] = len(self.edges)
                        self.edges.append({})
                        self.outputs.append([])
                    node = self.edges[node][c]
                self.outputs[node].append((layer, word, bool(LATIN.fullmatch(word))))
        self.fail = [0] * len(self.edges)
        queue = deque(self.edges[0].values())
        while queue:
            node = queue.popleft()
            for c, child in self.edges[node].items():
                queue.append(child)
                link = self.fail[node]
                while link and c not in self.edges[link]:
                    link = self.fail[link]
                self.fail[child] = self.edges[link].get(c, 0)
                self.outputs[child].extend(self.outputs[self.fail[child]])

    def finditer(self, text):
        n = len(text)
        blocked = bytearray(n)
        chosen = {}
        fallback = []
        for m in self.special.finditer(text):
            if m.lastgroup == "keep":
                chosen[m.start()] = m
                blocked[m.start() : m.end()] = bytes([1]) * len(m.group())
            else:
                fallback.append(m)
        node = 0
        candidates = [{}, {}]
        boundaries = None
        for end, c in enumerate(text.translate(WIDTHS), 1):
            while node and c not in self.edges[node]:
                node = self.fail[node]
            node = self.edges[node].get(c, 0)
            for layer, key, widths in self.outputs[node]:
                start = end - len(key)
                exact = text.startswith(key, start)
                if not exact and not widths:
                    continue
                if start and self.word_char(key[0]) and self.word_char(text[start - 1]):
                    continue
                if end < n and self.word_char(key[-1]) and self.word_char(text[end]):
                    continue
                # A generated noun cannot take a slice out of a conjugated
                # verb or a compound. Leave number + unit to the counter rules.
                if layer == 0 and not key.isascii() and len(key) != n:
                    if start and text[start - 1].isdecimal():
                        continue
                    if boundaries is None:
                        boundaries = self.boundaries(text)
                candidates[layer].setdefault(start, []).append((len(key), exact, key))
        # Reserve all higher-layer intervals before considering earlier starts
        # in the lower layer. Within a layer prefer leftmost, then longest.
        for layer in (1, 0):
            for start in range(n):
                if start not in candidates[layer] or blocked[start]:
                    continue
                for size, _, key in sorted(candidates[layer][start], reverse=True):
                    if 1 not in blocked[start : start + size]:
                        if boundaries is not None and not key.isascii():
                            if layer == 1:
                                boundaries.update((start, start + size))
                            elif (
                                start not in boundaries
                                or start + size not in boundaries
                            ):
                                continue
                        chosen[start] = Term(text, start, key, layer)
                        blocked[start : start + size] = bytes([1]) * size
                        break
        for m in fallback:
            if 1 not in blocked[m.start() : m.end()]:
                chosen[m.start()] = m
        for start in range(n):
            if start in chosen:
                yield chosen[start]

    def sub(self, replace, text):
        parts = []
        end = 0
        for match in self.finditer(text):
            parts.extend((text[end : match.start()], replace(match)))
            end = match.end()
        return "".join(parts) + text[end:]
