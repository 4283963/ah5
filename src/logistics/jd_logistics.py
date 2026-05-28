import hashlib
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


class JDLogisticsProvider(BaseLogisticsProvider):
    provider_name = "JD"

    def __init__(self, api_key: str = "", api_url: str = "", timeout_seconds: float = 10.0):
        super().__init__(api_key, api_url, timeout_seconds)

    def _generate_sign(self, timestamp: str, data: str) -> str:
        raw = f"{self.api_key}{timestamp}{data}"
        return hashlib.sha256(raw.encode()).hexdigest()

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
        jd_rate = 0.9
        estimated_cost = round(estimated_cost * jd_rate, 2)

        delivery_hours = min(96, max(8, distance * 3 + 8))

        return QuoteResponse(
            provider="JD",
            estimated_cost=estimated_cost,
            estimated_delivery_hours=delivery_hours,
            service_type="京东快递",
            valid_until=datetime.utcnow() + timedelta(hours=24),
        )

    def create_order(self, request: CreateOrderRequest) -> CreateOrderResponse:
        logistics_no = f"JD{datetime.utcnow().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"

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
        estimated_cost = round(estimated_cost * 0.9, 2)

        delivery_hours = min(96, max(8, distance * 3 + 8))

        return CreateOrderResponse(
            success=True,
            logistics_order_no=logistics_no,
            provider="JD",
            estimated_cost=estimated_cost,
            estimated_delivery_hours=delivery_hours,
            tracking_url=f"https://www.jdl.com/order_tracking?orderNo={logistics_no}",
            message="京东物流订单创建成功",
        )

    def track_order(self, request: TrackOrderRequest) -> TrackOrderResponse:
        events = [
            TrackEvent(
                timestamp=datetime.utcnow() - timedelta(hours=20),
                status="已入库",
                description="货物已到达【广州分拣中心】",
                location="广州市",
            ),
            TrackEvent(
                timestamp=datetime.utcnow() - timedelta(hours=10),
                status="运输中",
                description="货物从【广州分拣中心】发出，正在运往【深圳分拨中心】",
                location="深圳市",
            ),
        ]

        return TrackOrderResponse(
            success=True,
            logistics_order_no=request.logistics_order_no,
            provider="JD",
            current_status=LogisticsOrderStatus.IN_TRANSIT,
            events=events,
            estimated_delivery_time=datetime.utcnow() + timedelta(hours=4),
            message="查询成功",
        )

    def cancel_order(self, request: CancelOrderRequest) -> CancelOrderResponse:
        return CancelOrderResponse(
            success=True,
            logistics_order_no=request.logistics_order_no,
            message="京东物流订单已取消",
        )