from typing import Dict, List, Optional

from src.common.resilience import TimeoutError
from src.config import settings
from src.logistics.jd_logistics import JDLogisticsProvider
from src.logistics.models import (
    CancelOrderRequest,
    CancelOrderResponse,
    CreateOrderRequest,
    CreateOrderResponse,
    LogisticsProvider,
    QuoteRequest,
    QuoteResponse,
    TrackOrderRequest,
    TrackOrderResponse,
)
from src.logistics.providers import BaseLogisticsProvider
from src.logistics.sf_express import SFExpressProvider


class LogisticsService:
    def __init__(self):
        self._providers: Dict[LogisticsProvider, BaseLogisticsProvider] = {
            LogisticsProvider.SF: SFExpressProvider(
                api_key=settings.logistics_sf_api_key,
                api_url=settings.logistics_sf_api_url,
                timeout_seconds=10.0,
            ),
            LogisticsProvider.JD: JDLogisticsProvider(
                api_key=settings.logistics_jd_api_key,
                api_url=settings.logistics_jd_api_url,
                timeout_seconds=10.0,
            ),
        }

    def get_provider(self, provider: LogisticsProvider) -> BaseLogisticsProvider:
        return self._providers[provider]

    def get_available_providers(self) -> List[LogisticsProvider]:
        return [p for p, inst in self._providers.items() if inst.is_available()]

    def get_provider_health(self) -> Dict[str, str]:
        return {p.value: inst.get_circuit_breaker_state() for p, inst in self._providers.items()}

    def get_quote(self, request: QuoteRequest) -> QuoteResponse:
        provider = self.get_provider(request.provider)
        return provider.get_quote(request)

    def get_all_quotes(self, request: QuoteRequest) -> List[QuoteResponse]:
        quotes = []
        errors = []
        for provider_name, provider_instance in self._providers.items():
            if not provider_instance.is_available():
                errors.append(f"{provider_name}: 熔断器已打开")
                continue

            req = QuoteRequest(
                provider=provider_name,
                sender=request.sender,
                receiver=request.receiver,
                items=request.items,
                expected_pickup_time=request.expected_pickup_time,
            )
            try:
                quote = provider_instance.get_quote(req)
                quotes.append(quote)
            except TimeoutError as e:
                errors.append(f"{provider_name}: 调用超时 - {e.message}")
            except Exception as e:
                errors.append(f"{provider_name}: 调用失败 - {str(e)}")

        quotes.sort(key=lambda q: q.estimated_cost)
        return quotes

    def get_best_quote(self, request: QuoteRequest) -> Optional[QuoteResponse]:
        quotes = self.get_all_quotes(request)
        if not quotes:
            return None
        return quotes[0]

    def create_order(self, request: CreateOrderRequest) -> CreateOrderResponse:
        provider = self.get_provider(request.provider)
        return provider.create_order(request)

    def create_order_with_fallback(
        self, request: CreateOrderRequest, preferred_order: Optional[List[LogisticsProvider]] = None
    ) -> CreateOrderResponse:
        provider_order = preferred_order or list(LogisticsProvider)
        last_error = None

        for provider_name in provider_order:
            provider = self._providers.get(provider_name)
            if not provider:
                continue
            if not provider.is_available():
                last_error = f"{provider_name.value}: 熔断器已打开"
                continue

            try:
                req = CreateOrderRequest(**request.model_dump())
                req.provider = provider_name
                return provider.create_order(req)
            except TimeoutError as e:
                last_error = f"{provider_name.value}: 调用超时 - {e.message}"
            except Exception as e:
                last_error = f"{provider_name.value}: 调用失败 - {str(e)}"

        return CreateOrderResponse(
            success=False,
            logistics_order_no="",
            provider=request.provider,
            estimated_cost=0,
            estimated_delivery_hours=0,
            message=f"所有物流商不可用: {last_error}",
        )

    def track_order(self, request: TrackOrderRequest) -> TrackOrderResponse:
        provider = self.get_provider(request.provider)
        return provider.track_order(request)

    def cancel_order(self, request: CancelOrderRequest) -> CancelOrderResponse:
        provider = self.get_provider(request.provider)
        return provider.cancel_order(request)

    def create_order_with_best_provider(
        self, request: CreateOrderRequest
    ) -> CreateOrderResponse:
        quote_request = QuoteRequest(
            provider=request.provider,
            sender=request.sender,
            receiver=request.receiver,
            items=request.items,
            expected_pickup_time=request.expected_pickup_time,
        )
        best_quote = self.get_best_quote(quote_request)
        if not best_quote:
            return self.create_order_with_fallback(request)

        request.provider = best_quote.provider
        try:
            provider = self.get_provider(best_quote.provider)
            return provider.create_order(request)
        except Exception:
            return self.create_order_with_fallback(request)