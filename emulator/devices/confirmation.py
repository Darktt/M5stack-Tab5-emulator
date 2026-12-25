"""One-shot confirmation of an expected operation on a selected simulated device."""

from . import DeviceError, DeviceSession


class ConfirmOnce:
    """Bind a trusted decision callback to a selection and immutable plan or stream."""

    def __init__(self, session: DeviceSession, expected, decide):
        if session._current().info != expected.device:
            raise DeviceError("selection_changed")
        self._selection = session._selection
        self._expected = expected
        self._decide = decide
        self._used = False

    def check(self, session, request):
        if self._used:
            raise DeviceError("confirmation_used")
        # Consume even on cancellation, mismatch or a reentrant decision.
        self._used = True
        if self._selection is not session._selection:
            raise DeviceError("selection_changed")
        if type(request) is not type(self._expected):
            raise DeviceError("operation_changed")
        if request != self._expected:
            raise DeviceError("confirmation_changed")
        if not callable(self._decide) or self._decide(request) is not True:
            raise DeviceError("denied")
        if self._selection is not session._selection:
            raise DeviceError("selection_changed")


def require_approval(session, request, approve):
    """Keep existing synchronous callbacks for callers deciding on the live request."""
    if isinstance(approve, ConfirmOnce):
        approve.check(session, request)
    elif not callable(approve) or approve(request) is not True:
        raise DeviceError("denied")
