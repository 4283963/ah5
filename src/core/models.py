from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field
from sqlalchemy import CheckConstraint, Column, DateTime, Float, Integer, String, UniqueConstraint

from src.database import Base


class WarehouseType(str, Enum):
    DC = "DC"
    STORE = "STORE"


class WarehouseStatus(str, Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class WarehouseDB(Base):
    __tablename__ = "warehouses"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    warehouse_type = Column(String, nullable=False)
    status = Column(String, default=WarehouseStatus.ACTIVE)
    province = Column(String)
    city = Column(String)
    district = Column(String)
    address = Column(String)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    max_capacity = Column(Float, default=0)
    delivery_radius_km = Column(Float, default=10.0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WarehouseCreate(BaseModel):
    code: str
    name: str
    warehouse_type: WarehouseType = WarehouseType.STORE
    status: WarehouseStatus = WarehouseStatus.ACTIVE
    province: Optional[str] = None
    city: Optional[str] = None
    district: Optional[str] = None
    address: Optional[str] = None
    latitude: float
    longitude: float
    max_capacity: float = 0
    delivery_radius_km: float = 10.0


class WarehouseUpdate(BaseModel):
    name: Optional[str] = None
    status: Optional[WarehouseStatus] = None
    address: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    max_capacity: Optional[float] = None
    delivery_radius_km: Optional[float] = None


class WarehouseResponse(BaseModel):
    id: int
    code: str
    name: str
    warehouse_type: WarehouseType
    status: WarehouseStatus
    province: Optional[str]
    city: Optional[str]
    district: Optional[str]
    address: Optional[str]
    latitude: float
    longitude: float
    max_capacity: float
    delivery_radius_km: float

    class Config:
        from_attributes = True


class SKUDB(Base):
    __tablename__ = "skus"

    id = Column(Integer, primary_key=True, index=True)
    sku_code = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    category = Column(String)
    unit = Column(String, default="件")
    weight_kg = Column(Float, default=0.1)
    volume_m3 = Column(Float, default=0.001)
    created_at = Column(DateTime, default=datetime.utcnow)


class SKUCreate(BaseModel):
    sku_code: str
    name: str
    category: Optional[str] = None
    unit: str = "件"
    weight_kg: float = 0.1
    volume_m3: float = 0.001


class SKUResponse(BaseModel):
    id: int
    sku_code: str
    name: str
    category: Optional[str]
    unit: str
    weight_kg: float
    volume_m3: float

    class Config:
        from_attributes = True


class InventoryDB(Base):
    __tablename__ = "inventories"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "sku_id", name="uq_warehouse_sku"),
        CheckConstraint("quantity >= 0", name="ck_quantity_non_negative"),
        CheckConstraint("reserved_quantity >= 0", name="ck_reserved_quantity_non_negative"),
        CheckConstraint("reserved_quantity <= quantity", name="ck_reserved_lte_quantity"),
        CheckConstraint("safety_stock >= 0", name="ck_safety_stock_non_negative"),
    )

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, index=True, nullable=False)
    sku_id = Column(Integer, index=True, nullable=False)
    quantity = Column(Integer, default=0)
    reserved_quantity = Column(Integer, default=0)
    safety_stock = Column(Integer, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class InventoryResponse(BaseModel):
    id: int
    warehouse_id: int
    sku_id: int
    sku_code: str
    sku_name: str
    quantity: int
    reserved_quantity: int
    available_quantity: int
    safety_stock: int

    class Config:
        from_attributes = True


class InventoryUpdate(BaseModel):
    quantity: Optional[int] = None
    reserved_quantity: Optional[int] = None
    safety_stock: Optional[int] = None