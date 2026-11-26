"""Run a dashboard review with progress and a bounded wait."""

from collections.abc import Callable
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic

from forgereview.worker.pipeline import PipelineResult


def run_dashboard_review(
    review: Callable[[Callable[[str], None]], PipelineResult],
    progress: Callable[[str], None],
    timeout: float = 35,
) -> PipelineResult:
    messages: SimpleQueue[str | PipelineResult | Exception] = SimpleQueue()
    cancelled = Event()

    def report(message: str) -> None:
        if cancelled.is_set():
            raise TimeoutError("The review timed out.")
        messages.put(message)

    def run() -> None:
        try:
            messages.put(review(report))
        except Exception as error:
            messages.put(error)

    deadline = monotonic() + timeout
    Thread(target=run, daemon=True).start()
    try:
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("The review timed out.")
            message = messages.get(timeout=remaining)
            if isinstance(message, Exception):
                raise message
            if isinstance(message, PipelineResult):
                return message
            progress(message)
    except Empty as exc:
        raise TimeoutError("The review timed out.") from exc
    finally:
        cancelled.set()
