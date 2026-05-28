import functools
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Optional, Tuple


class CircuitBreakerState:
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: int = 30,
        allowed_half_open_calls: int = 1,
    ):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.allowed_half_open_calls = allowed_half_open_calls

        self._state = CircuitBreakerState.CLOSED
        self._failure_count = 0
        self._half_open_calls = 0
        self._opened_at: Optional[datetime] = None
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        return self._state

    def _on_success(self):
        with self._lock:
            if self._state == CircuitBreakerState.HALF_OPEN:
                self._half_open_calls -= 1
                if self._half_open_calls <= 0:
                    self._state = CircuitBreakerState.CLOSED
                    self._failure_count = 0
            else:
                self._failure_count = 0

    def _on_failure(self):
        with self._lock:
            if self._state == CircuitBreakerState.HALF_OPEN:
                self._state = CircuitBreakerState.OPEN
                self._opened_at = datetime.utcnow()
                self._half_open_calls = 0
            elif self._state == CircuitBreakerState.CLOSED:
                self._failure_count += 1
                if self._failure_count >= self.failure_threshold:
                    self._state = CircuitBreakerState.OPEN
                    self._opened_at = datetime.utcnow()

    def allow_request(self) -> Tuple[bool, str]:
        with self._lock:
            if self._state == CircuitBreakerState.CLOSED:
                return True, ""
            elif self._state == CircuitBreakerState.OPEN:
                if self._opened_at and datetime.utcnow() - self._opened_at > timedelta(
                    seconds=self.recovery_timeout
                ):
                    self._state = CircuitBreakerState.HALF_OPEN
                    self._half_open_calls = self.allowed_half_open_calls
                    return True, "half_open"
                wait_time = self.recovery_timeout - (datetime.utcnow() - self._opened_at).seconds if self._opened_at else self.recovery_timeout
                return False, f"circuit_open, wait {wait_time}s"
            elif self._state == CircuitBreakerState.HALF_OPEN:
                if self._half_open_calls > 0:
                    self._half_open_calls -= 1
                    return True, "half_open"
                return False, "too_many_half_open_calls"
            return False, "unknown_state"

    def record_success(self):
        self._on_success()

    def record_failure(self):
        self._on_failure()


class RetryConfig:
    def __init__(
        self,
        max_retries: int = 3,
        initial_delay: float = 0.5,
        max_delay: float = 10.0,
        backoff_multiplier: float = 2.0,
        retry_on_exceptions: tuple = (Exception,),
    ):
        self.max_retries = max_retries
        self.initial_delay = initial_delay
        self.max_delay = max_delay
        self.backoff_multiplier = backoff_multiplier
        self.retry_on_exceptions = retry_on_exceptions


class TimeoutError(Exception):
    def __init__(self, message: str, duration: float):
        self.duration = duration
        super().__init__(message)


def with_retry_and_timeout(
    retry_config: Optional[RetryConfig] = None,
    timeout_seconds: float = 10.0,
    circuit_breaker: Optional[CircuitBreaker] = None,
):
    retry_config = retry_config or RetryConfig()

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            last_exception = None
            delay = retry_config.initial_delay

            for attempt in range(retry_config.max_retries + 1):
                if circuit_breaker:
                    allowed, reason = circuit_breaker.allow_request()
                    if not allowed:
                        raise TimeoutError(
                            f"熔断器已打开: {reason}",
                            0,
                        )

                try:
                    start_time = time.time()
                    result = func(*args, **kwargs)
                    duration = time.time() - start_time

                    if duration > timeout_seconds:
                        raise TimeoutError(
                            f"调用超时，耗时{duration:.2f}s，超过{timeout_seconds}s限制",
                            duration,
                        )

                    if circuit_breaker:
                        circuit_breaker.record_success()

                    return result

                except retry_config.retry_on_exceptions as e:
                    last_exception = e
                    if circuit_breaker:
                        circuit_breaker.record_failure()

                    if attempt >= retry_config.max_retries:
                        break

                    time.sleep(delay)
                    delay = min(
                        delay * retry_config.backoff_multiplier,
                        retry_config.max_delay,
                    )

            raise TimeoutError(
                f"调用失败，已重试{retry_config.max_retries}次: {str(last_exception)}",
                0,
            ) if last_exception else TimeoutError("调用失败", 0)

        return wrapper

    return decorator