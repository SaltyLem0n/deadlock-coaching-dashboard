"""Interruptible playback pacing; the shared runner lock makes pause atomic."""
from contextlib import contextmanager
import threading
import time


class PlaybackGate:
    def __init__(self, lock):
        self.condition = threading.Condition(lock)
        self.paused = False

    @contextmanager
    def frame(self, stop):
        with self.condition:
            while self.paused and not stop.is_set():
                self.condition.wait()
            yield not stop.is_set()

    def wait(self, stop, delay):
        remaining = max(0, delay)
        with self.condition:
            while not stop.is_set():
                if self.paused:
                    self.condition.wait()
                elif remaining <= 0:
                    return True
                else:
                    started = time.monotonic()
                    self.condition.wait(remaining)
                    remaining -= time.monotonic() - started
            return False

    def set_paused(self, paused):
        with self.condition:
            self.paused = paused
            self.condition.notify_all()

    def wake(self):
        with self.condition:
            self.condition.notify_all()
