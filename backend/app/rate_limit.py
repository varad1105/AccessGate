from collections import defaultdict, deque
from collections.abc import Callable
import math
import threading
import time

from app.errors import ApiError

LOGIN_WINDOW_SECONDS = 60
MAX_FAILED_LOGINS_PER_IP = 8
MAX_LOGIN_ATTEMPTS_PER_IP_USER = 12


class LoginRateLimiter:
    """In-memory sliding-window limiter for login attempts."""

    def __init__(
        self,
        window_seconds: int = LOGIN_WINDOW_SECONDS,
        max_failed_per_ip: int = MAX_FAILED_LOGINS_PER_IP,
        max_attempts_per_ip_user: int = MAX_LOGIN_ATTEMPTS_PER_IP_USER,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window_seconds = window_seconds
        self.max_failed_per_ip = max_failed_per_ip
        self.max_attempts_per_ip_user = max_attempts_per_ip_user
        self._clock = clock
        self._lock = threading.Lock()
        self._failed_by_ip: dict[str, deque[float]] = defaultdict(deque)
        self._attempts_by_ip_user: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _retry_after(self, bucket: deque[float], now: float) -> int:
        remaining = self.window_seconds - (now - bucket[0])
        return max(1, math.ceil(remaining))

    def check_allowed(self, client_ip: str, username: str) -> None:
        now = self._clock()
        with self._lock:
            ip_bucket = self._failed_by_ip.get(client_ip)
            if ip_bucket is not None:
                self._prune(ip_bucket, now)
                if not ip_bucket:
                    del self._failed_by_ip[client_ip]
                elif len(ip_bucket) >= self.max_failed_per_ip:
                    retry_after = self._retry_after(ip_bucket, now)
                    raise ApiError(
                        429,
                        "RATE_LIMITED",
                        "Too many login attempts. Please try again later.",
                        details={"retry_after_seconds": retry_after},
                        headers={"Retry-After": str(retry_after)},
                    )

            user_key = (client_ip, username)
            user_bucket = self._attempts_by_ip_user.get(user_key)
            if user_bucket is not None:
                self._prune(user_bucket, now)
                if not user_bucket:
                    del self._attempts_by_ip_user[user_key]
                elif len(user_bucket) >= self.max_attempts_per_ip_user:
                    retry_after = self._retry_after(user_bucket, now)
                    raise ApiError(
                        429,
                        "RATE_LIMITED",
                        "Too many login attempts. Please try again later.",
                        details={"retry_after_seconds": retry_after},
                        headers={"Retry-After": str(retry_after)},
                    )

    def record_attempt(self, client_ip: str, username: str, succeeded: bool) -> None:
        now = self._clock()
        with self._lock:
            user_key = (client_ip, username)
            user_bucket = self._attempts_by_ip_user[user_key]
            self._prune(user_bucket, now)
            user_bucket.append(now)

            if not succeeded:
                ip_bucket = self._failed_by_ip[client_ip]
                self._prune(ip_bucket, now)
                ip_bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._failed_by_ip.clear()
            self._attempts_by_ip_user.clear()


login_rate_limiter = LoginRateLimiter()
