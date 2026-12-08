# utils/error_handling.py

from fastapi import HTTPException, status
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from typing import Callable, TypeVar
from functools import wraps
from loguru import logger

T = TypeVar('T')

def handle_exceptions(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to handle exceptions in a standardized way
    """
    @wraps(func)
    async def wrapper(*args, **kwargs) -> T:
        try:
            return await func(*args, **kwargs)
        except (HTTPException, IntegrityError, OperationalError, DataError):
            # HTTPExceptions are already formatted. The database errors go on
            # to the handlers every app registers (exception_handlers.py:
            # 409 / 503 / 400); swallowing them here made every constraint
            # violation a constant 500 (CL-04).
            raise
        except Exception as e:
            # Argument TYPES and keyword NAMES only, never values: every
            # handler decorated with this receives its request body, and the
            # Capa 3 bodies carry plaintext secrets (DeviceCredentialCreate.
            # secret, RotationStartRequest.secret). Dumping them wrote a
            # tenant's CWMP fleet password into loguru on any 500.
            logger.error(
                f"{func.__name__} args={[type(a).__name__ for a in args]} "
                f"kwargs={sorted(kwargs)}"
            )
            logger.error(f"Unexpected error in {func.__name__}: {str(e)}")
            # Convert generic exceptions to HTTPException. The detail is a
            # constant (security audit #90): exception text (DSNs, SQL,
            # secrets) stays in the server log above, never in the response.
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Internal server error",
            )
    return wrapper