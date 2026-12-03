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


def id_list(value: str | int | None, what: str = "value") -> list[int]:
    """Parses a filter that may hold one id or several ("3" or "3,7,9")."""
    if value is None or value == "":
        return []
    if isinstance(value, int):
        return [value]
    out = []
    for part in str(value).split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or len(part) > 9:
            raise invalid(f"Choose a valid {what}.")
        out.append(int(part))
    if len(out) > 200:
        raise invalid(f"Choose fewer than 200 of {what}.")
    return sorted(set(out))


def word_list(value: str | None, allowed, what: str = "value") -> list[str]:
    """Parses "High,Urgent" style filters and rejects anything not in `allowed`."""
    out = sorted({p.strip() for p in (value or "").split(",") if p.strip()})
    if set(out) - set(allowed):
        raise invalid(f"Unknown {what}.")
    return out
