"""Retry helper with injectable sleep."""

import time


def retry(operation, attempts=4, base_delay=0.5, sleep=time.sleep):
    delays = []
    for attempt in range(attempts):
        try:
            return operation(), delays
        except RuntimeError:
            if attempt == attempts - 1:
                raise
            delay = base_delay * (attempt + 1)
            delays.append(delay)
            sleep(delay)
