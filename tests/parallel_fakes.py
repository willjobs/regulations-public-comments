"""Fakes that the library's worker processes can import."""

import os
import signal
import time

from .test_build_library import FakeS3, Provider


def environment_provider():
    """A provider that refuses to run with a credential or more than one numeric thread."""
    assert "REGULATIONS_GOV_API_KEY" not in os.environ
    assert os.environ["OMP_NUM_THREADS"] == os.environ["OPENBLAS_NUM_THREADS"] == "1"
    return Provider()


class CrashingS3(FakeS3):
    """Kill the process that reads one docket's comments, and fail another's."""

    def __init__(self, files, *, killed, broken):
        super().__init__(files)
        self.killed, self.failing = killed, broken

    def get(self, url, params=None, limit=None):
        if params is None and self.killed in url:
            os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
        if params is None and self.failing in url:
            raise ValueError("synthetic failure")
        return super().get(url, params, limit)


class StalledS3(FakeS3):
    """List normally but never finish reading a comment."""

    def get(self, url, params=None, limit=None):
        if params is None:
            time.sleep(600)
        return super().get(url, params, limit)
