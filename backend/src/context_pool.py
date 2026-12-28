"""A thread pool whose threads see the context of whoever hands them work.

``ThreadPoolExecutor`` starts its threads with an empty context, so a ``ContextVar`` that describes the job (is this one of
Fleece's clips? ``edit_fx.env.fleece_job``) would read as its default in there.
"""

from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from typing import Any, Callable


class ContextPool(ThreadPoolExecutor):
    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future:
        # A copy each: one context cannot be entered by two threads at a time.
        return super().submit(copy_context().run, fn, *args, **kwargs)
