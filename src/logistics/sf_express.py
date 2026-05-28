import hashlib
import time
import uuid
from datetime import datetime, timedelta
from typing import Optional

from src.logistics.models import (
    CancelOrderRequest,
    CancelOrderResponse,
    CreateOrderRequest,
    CreateOrderResponse,
    LogisticsOrderStatus,
    QuoteRequest,
    QuoteResponse,
    TrackEvent,
    TrackOrderRequest,
    TrackOrderResponse,
)
from src.logistics.providers import BaseLogisticsProvider


class SFExpressProvider(BaseLogisticsProvider):
    provider_name = "SF"

    def __init__(self, api_key: str = "", api_url: str = "", timeout_seconds: float = 10.0):
        super().__init__(api_key, api_url, timeout_seconds)

    def _generate_sign(self, timestamp: str, data: str) -> str:
        raw = f"{self.api_key}{timestamp}{data}"
        return hashlib.md5(raw.encode()).hexdigest().upper()

    def get_quote(self, request: QuoteRequest) -> QuoteResponse:
        total_weight = sum(item.weight_kg * item.quantity for item in request.items)
        total_volume = sum(item.volume_m3 * item.quantity for item in request.items)

        if request.sender.latitude and request.sender.longitude and request.receiver.latitude and request.receiver.longitude:
            from geopy.distance import geodesic
            distance = geodesic(
                (request.sender.latitude, request.sender.longitude),
                (request.receiver.latitude, request.receiver.longitude),
            ).kilometers
        else:
            distance = 10.0

        estimated_cost = self._calculate_estimated_cost(distance, total_weight, total_volume)
        sf_rate = 1.2
        estimated_cost = round(estimated_cost * sf_rate, 2)

        delivery_hours = min(72, max(4, distance * 2 + 4))

        return QuoteResponse(
            provider="SF",
            estimated_cost=estimated_cost,
            estimated_delivery_hours=delivery_hours,
            service_type="顺丰标快",
            valid_until=datetime.utcnow() + timedelta(hours=24),
        )

    def create_order(self, request: CreateOrderRequest) -> CreateOrderResponse:
        logistics_no = f"SF{datetime.utcnow().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"

        total_weight = sum(item.weight_kg * item.quantity for item in request.items)
        total_volume = sum(item.volume_m3 * item.quantity for item in request.items)

        if request.sender.latitude and request.sender.longitude and request.receiver.latitude and request.receiver.longitude:
            from geopy.distance import geodesic
            distance = geodesic(
                (request.sender.latitude, request.sender.longitude),
                (request.receiver.latitude, request.receiver.longitude),
            ).kilometers
        else:
            distance = 10.0

        estimated_cost = self._calculate_estimated_cost(distance, total_weight, total_volume)
        estimated_cost = round(estimated_cost * 1.2, 2)

        delivery_hours = min(72, max(4, distance * 2 + 4))

        return CreateOrderResponse(
            success=True,
            logistics_order_no=logistics_no,
            provider="SF",
            estimated_cost=estimated_cost,
            estimated_delivery_hours=delivery_hours,
            tracking_url=f"https://www.sf-express.com/cn/sc/dynamic_functions/waybill/#search/bill-number/{logistics_no}",
            message="顺丰订单创建成功",
        )

    def track_order(self, request: TrackOrderRequest) -> TrackOrderResponse:
        events = [
            TrackEvent(
                timestamp=datetime.utcnow() - timedelta(hours=24),
                status="已揽收",
                description="快件已到达【深圳集散中心】",
                location="深圳市",
            ),
            TrackEvent(
                timestamp=datetime.utcnow() - timedelta(hours=12),
                status="运输中",
                description="快件已从【深圳集散中心】发出，下一站【广州转运中心】",
                location="广州市",
            ),
            TrackEvent(
                timestamp=datetime.utcnow() - timedelta(hours=2),
                status="派送中",
                description="快件正在派送中，快递员：张师傅 13800138000",
                location="广州市天河区",
            ),
        ]

        return TrackOrderResponse(
            success=True,
            logistics_order_no=request.logistics_order_no,
            provider="SF",
            current_status=LogisticsOrderStatus.IN_TRANSIT,
            events=events,
            estimated_delivery_time=datetime.utcnow() + timedelta(hours=2),
            message="查询成功",
        )

    def cancel_order(self, request: CancelOrderRequest) -> CancelOrderResponse:
        return CancelOrderResponse(
            success=True,
            logistics_order_no=request.logistics_order_no,
            message="顺丰订单已取消",
        )