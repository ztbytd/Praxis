class PraxisError(Exception):
    code = "PRAXIS_ERROR"
    status_code = 400

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(PraxisError):
    code = "NOT_FOUND"
    status_code = 404


class ConflictError(PraxisError):
    code = "CONFLICT"
    status_code = 409


class UnauthorizedError(PraxisError):
    code = "UNAUTHORIZED"
    status_code = 401


class ForbiddenError(PraxisError):
    code = "FORBIDDEN"
    status_code = 403


class DomainValidationError(PraxisError):
    code = "VALIDATION_ERROR"
    status_code = 422


class ConfigurationError(PraxisError):
    code = "CONFIGURATION_ERROR"
    status_code = 503
