from abc import ABC, abstractmethod
from typing import Optional

import httpx

from src.common.resilience import (
    CircuitBreaker,
    RetryConfig,
    with_retry_and_timeout,
)
from src.logistics.models import (
    CancelOrderRequest,
    CancelOrderResponse,
    CreateOrderRequest,
    CreateOrderResponse,
    QuoteRequest,
    QuoteResponse,
    TrackOrderRequest,
    TrackOrderResponse,
)


class BaseLogisticsProvider(ABC):
    provider_name: str = "base"

    def __init__(self, api_key: str = "", api_url: str = "", timeout_seconds: float = 10.0):
        self.api_key = api_key
        self.api_url = api_url
        self.timeout_seconds = timeout_seconds
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=5,
            recovery_timeout=30,
        )
        self._retry_config = RetryConfig(
            max_retries=3,
            initial_delay=0.2,
            max_delay=5.0,
            backoff_multiplier=2.0,
            retry_on_exceptions=(httpx.TimeoutException, httpx.TransportError, ConnectionError),
        )

    def _make_http_request(self, method: str, path: str, json_data: Optional[dict] = None) -> dict:
        url = f"{self.api_url.rstrip('/')}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        @with_retry_and_timeout(
            retry_config=self._retry_config,
            timeout_seconds=self.timeout_seconds,
            circuit_breaker=self._circuit_breaker,
        )
        def _do_request():
            with httpx.Client(timeout=self.timeout_seconds) as client:
                if method.upper() == "POST":
                    resp = client.post(url, json=json_data, headers=headers)
                else:
                    resp = client.get(url, params=json_data, headers=headers)
                resp.raise_for_status()
                return resp.json()

        return _do_request()

    @abstractmethod
    def get_quote(self, request: QuoteRequest) -> QuoteResponse:
        pass

    @abstractmethod
    def create_order(self, request: CreateOrderRequest) -> CreateOrderResponse:
        pass

    @abstractmethod
    def track_order(self, request: TrackOrderRequest) -> TrackOrderResponse:
        pass

    @abstractmethod
    def cancel_order(self, request: CancelOrderRequest) -> CancelOrderResponse:
        pass

    def is_available(self) -> bool:
        return self._circuit_breaker.state != "OPEN"

    def get_circuit_breaker_state(self) -> str:
        return self._circuit_breaker.state

    def _calculate_estimated_cost(
        self,
        distance_km: float,
        total_weight_kg: float,
        total_volume_m3: float,
    ) -> float:
        base_fee = 8.0
        distance_fee = distance_km * 1.5
        weight_fee = total_weight_kg * 2.0
        volume_fee = total_volume_m3 * 50.0
        total = base_fee + distance_fee + weight_fee + volume_fee
        return round(total, 2)