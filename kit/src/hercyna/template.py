"""The file that `hercyna init` writes."""

TEMPLATE = '''"""A memory store for hercyna check. Replace the two method bodies with calls to your own store.

    hercyna check {file}

A new {name}() is made for every case, so nothing leaks from one case to the next.
"""


class {name}:
    def __init__(self):
        self.records = []

    def add(self, records):
        """One full history, oldest first. Each record has .id, .date (YYYY-MM-DD) and .text."""
        self.records.extend(records)

    def search(self, query, as_of):
        """Return what your store hands to an agent: a string or a list of strings, one fact on each line.

        `as_of` is the date of the request. Use it to notice that an approval has expired.
        The check keeps the first 1,000 tokens of what you return.
        """
        words = {{w.strip(".,?!:;()").lower() for w in query.split() if len(w) > 3}}
        scored = [(sum(w in r.text.lower() for w in words), i) for i, r in enumerate(self.records)]
        best = sorted((s for s in scored if s[0]), key=lambda s: (-s[0], -s[1]))[:20]
        return [self.records[i].text for _, i in best]
'''


def render(stem: str) -> str:
    name = "".join(part.capitalize() for part in stem.split("_") if part) or "MyStore"
    return TEMPLATE.format(file=f"{stem}.py", name=name)
