from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel


class LogisticsProvider(str, Enum):
    SF = "SF"
    JD = "JD"


class LogisticsOrderStatus(str, Enum):
    CREATED = "CREATED"
    PICKED_UP = "PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ShippingAddress(BaseModel):
    name: str
    phone: str
    province: str
    city: str
    district: str
    address: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class ShippingItem(BaseModel):
    sku_code: str
    sku_name: str
    quantity: int
    weight_kg: float = 0.1
    volume_m3: float = 0.001


class QuoteRequest(BaseModel):
    provider: LogisticsProvider
    sender: ShippingAddress
    receiver: ShippingAddress
    items: list[ShippingItem]
    expected_pickup_time: Optional[datetime] = None


class QuoteResponse(BaseModel):
    provider: LogisticsProvider
    estimated_cost: float
    estimated_delivery_hours: float
    service_type: str
    currency: str = "CNY"
    valid_until: Optional[datetime] = None


class CreateOrderRequest(BaseModel):
    provider: LogisticsProvider
    order_no: str
    sender: ShippingAddress
    receiver: ShippingAddress
    items: list[ShippingItem]
    expected_pickup_time: Optional[datetime] = None
    remark: Optional[str] = None


class CreateOrderResponse(BaseModel):
    success: bool
    logistics_order_no: str
    provider: LogisticsProvider
    estimated_cost: float
    estimated_delivery_hours: float
    tracking_url: Optional[str] = None
    message: str = ""


class TrackOrderRequest(BaseModel):
    provider: LogisticsProvider
    logistics_order_no: str


class TrackEvent(BaseModel):
    timestamp: datetime
    status: str
    description: str
    location: Optional[str] = None


class TrackOrderResponse(BaseModel):
    success: bool
    logistics_order_no: str
    provider: LogisticsProvider
    current_status: LogisticsOrderStatus
    events: list[TrackEvent] = []
    estimated_delivery_time: Optional[datetime] = None
    message: str = ""


class CancelOrderRequest(BaseModel):
    provider: LogisticsProvider
    logistics_order_no: str
    reason: str


class CancelOrderResponse(BaseModel):
    success: bool
    logistics_order_no: str
    message: str = ""