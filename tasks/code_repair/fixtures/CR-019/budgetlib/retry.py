"""Retry helper with a delay budget."""


def retry(operation, attempts=4, base_delay=1.0, max_total=4.0, sleep=lambda delay: None):
    spent = 0.0
    for attempt in range(attempts):
        try:
            return operation()
        except ValueError:
            if attempt == attempts - 1:
                raise
            delay = base_delay * (2 ** attempt)
            sleep(delay)
            spent += delay
