"""Simple tally counter."""


class Tally:
    counts = {}

    def __init__(self, name):
        self.name = name

    def add(self, key, amount=1):
        Tally.counts[key] = Tally.counts.get(key, 0) + amount

    def get(self, key):
        return Tally.counts.get(key, 0)

    def total(self):
        return sum(Tally.counts.values())
