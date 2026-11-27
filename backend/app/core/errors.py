"""Error types with safe, user-facing messages. Internal details are logged, never returned."""
from fastapi import HTTPException


class AppError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status_code=status, detail={"code": code, "message": message})


def not_found(what: str = "Record") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def forbidden(message: str = "You do not have permission to do this.") -> AppError:
    return AppError(403, "FORBIDDEN", message)


def conflict(message: str, code: str = "CONFLICT") -> AppError:
    return AppError(409, code, message)


def invalid(message: str, code: str = "INVALID") -> AppError:
    return AppError(422, code, message)
