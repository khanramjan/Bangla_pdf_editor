"""Runs PDF work in a child process, so a bad or huge file cannot freeze or crash the app."""

import logging
import multiprocessing
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from .models import Problem

logger = logging.getLogger(__name__)

JOB_SECONDS = 20
_FAILED = "Something in this PDF could not be read. Nothing was changed."


def _serve(connection: Connection) -> None:
    while True:
        try:
            job, arguments = connection.recv()
        except (EOFError, KeyboardInterrupt):
            return
        try:
            connection.send(("done", job(*arguments)))
        except Problem as problem:
            connection.send(("problem", str(problem)))
        except Exception:  # the child must stay alive whatever a broken file does
            logger.exception("PDF job %s failed", job.__name__)
            connection.send(("problem", _FAILED))


class Worker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: multiprocessing.Process | None = None
        self._connection: Connection | None = None

    def run(self, job: Callable[..., Any], *arguments: Any, timeout_seconds: float = JOB_SECONDS) -> Any:
        with self._lock:
            if self._process is None or not self._process.is_alive():
                self._start()
            try:
                self._connection.send((job, arguments))
                if not self._connection.poll(timeout_seconds):
                    self._stop()
                    raise Problem("This took too long and was stopped. Nothing was changed.")
                outcome, value = self._connection.recv()
            except (EOFError, BrokenPipeError, ConnectionResetError) as error:
                self._stop()
                raise Problem(_FAILED) from error
        if outcome == "problem":
            raise Problem(value)
        return value

    def _start(self) -> None:
        context = multiprocessing.get_context("spawn")
        self._connection, child_end = context.Pipe()
        self._process = context.Process(target=_serve, args=(child_end,), daemon=True)
        self._process.start()
        child_end.close()

    def _stop(self) -> None:
        if self._process is not None:
            self._process.kill()
            self._process.join()
            self._connection.close()
        self._process = None

    def close(self) -> None:
        with self._lock:
            self._stop()
