"""Exception hierarchy. Every error carries a user-facing message."""


class SnapCastError(Exception):
    """Base class. ``user_message`` is safe to show in the UI."""

    def __init__(self, message: str, *, detail: str = ""):
        super().__init__(message)
        self.user_message = message
        self.detail = detail


class UnsupportedPlatformError(SnapCastError):
    pass


class PermissionRequiredError(SnapCastError):
    """The operation needs administrator/root rights the user has not granted."""


class IntegrityError(SnapCastError):
    """Checksum or signature verification failed."""


class InsufficientStorageError(SnapCastError):
    pass


class UnsafePathError(SnapCastError):
    """A path escaped its allowed root or is otherwise unsafe."""


class CommandError(SnapCastError):
    def __init__(self, message: str, *, returncode: int | None = None, output: str = ""):
        super().__init__(message, detail=output)
        self.returncode = returncode
        self.output = output


class CancelledError(SnapCastError):
    def __init__(self, message: str = "Operation cancelled by user."):
        super().__init__(message)


class NetworkUnavailableError(SnapCastError):
    pass


class DriveDisconnectedError(SnapCastError):
    """The SnapCast USB drive disappeared during an operation."""


class IncompatibleBackupError(SnapCastError):
    pass
