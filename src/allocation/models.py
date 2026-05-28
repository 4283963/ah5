from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Float, Integer, String

from src.database import Base


class AllocationStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class AllocationOrderDB(Base):
    __tablename__ = "allocation_orders"

    id = Column(Integer, primary_key=True, index=True)
    order_no = Column(String, unique=True, index=True, nullable=False)
    source_warehouse_id = Column(Integer, index=True, nullable=False)
    target_warehouse_id = Column(Integer, index=True, nullable=False)
    sku_id = Column(Integer, index=True, nullable=False)
    quantity = Column(Integer, nullable=False)
    unit_cost = Column(Float, default=0)
    total_cost = Column(Float, default=0)
    logistics_provider = Column(String)
    logistics_order_no = Column(String)
    status = Column(String, default=AllocationStatus.PENDING.value)
    priority = Column(Integer, default=0)
    reason = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AllocationItem(BaseModel):
    sku_code: str
    required_quantity: int


class AllocationRequest(BaseModel):
    target_warehouse_code: str
    items: List[AllocationItem]
    priority: int = 0


class AllocationPlan(BaseModel):
    request_id: str
    target_warehouse_code: str
    target_warehouse_id: int
    items: List["AllocationPlanItem"] = []
    total_cost: float = 0
    total_fulfilled: int = 0
    total_requested: int = 0
    fulfill_rate: float = 0
    is_feasible: bool = True
    stock_alerts: List[dict] = []
    safety_stock_adjustments: List[dict] = []


class AllocationPlanItem(BaseModel):
    sku_code: str
    sku_id: int
    requested_quantity: int
    allocated_quantity: int
    allocations: List["SingleAllocation"] = []
    sku_total_cost: float = 0


class SingleAllocation(BaseModel):
    source_warehouse_code: str
    source_warehouse_id: int
    quantity: int
    unit_cost: float
    distance_km: float
    logistics_provider: str


class AllocationOrderResponse(BaseModel):
    id: int
    order_no: str
    source_warehouse_id: int
    source_warehouse_code: str
    target_warehouse_id: int
    target_warehouse_code: str
    sku_id: int
    sku_code: str
    quantity: int
    unit_cost: float
    total_cost: float
    logistics_provider: Optional[str]
    logistics_order_no: Optional[str]
    status: AllocationStatus
    priority: int
    reason: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


AllocationPlan.model_rebuild()
AllocationPlanItem.model_rebuild()