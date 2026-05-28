from datetime import date, datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel
from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)

from src.database import Base


class WeatherType(str, Enum):
    SUNNY = "SUNNY"
    CLOUDY = "CLOUDY"
    RAINY = "RAINY"
    STORMY = "STORMY"
    SNOWY = "SNOWY"
    HOT = "HOT"
    COLD = "COLD"


class SalesHistoryDB(Base):
    __tablename__ = "sales_history"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "sku_id", "sales_date", name="uq_wh_sku_date"),
        CheckConstraint("quantity >= 0", name="ck_sales_quantity_non_negative"),
    )

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, index=True, nullable=False)
    sku_id = Column(Integer, index=True, nullable=False)
    sales_date = Column(Date, index=True, nullable=False)
    quantity = Column(Integer, nullable=False, default=0)
    revenue = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)


class WeatherDataDB(Base):
    __tablename__ = "weather_data"
    __table_args__ = (
        UniqueConstraint("city", "weather_date", name="uq_city_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    city = Column(String, index=True, nullable=False)
    weather_date = Column(Date, index=True, nullable=False)
    weather_type = Column(String, nullable=False)
    temperature_avg = Column(Float)
    temperature_max = Column(Float)
    temperature_min = Column(Float)
    precipitation_mm = Column(Float, default=0.0)
    humidity = Column(Float)
    wind_speed_kmh = Column(Float)
    created_at = Column(DateTime, default=datetime.utcnow)


class SafetyStockConfigDB(Base):
    __tablename__ = "safety_stock_config"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "sku_id", name="uq_wh_sku_safety_config"),
    )

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, index=True, nullable=False)
    sku_id = Column(Integer, index=True, nullable=False)
    base_safety_stock = Column(Integer, default=0)
    forecast_days = Column(Integer, default=7)
    service_level_factor = Column(Float, default=1.65)
    weather_sensitivity = Column(Float, default=0.0)
    last_calculated_at = Column(DateTime)
    last_calculated_safety_stock = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SalesRecordCreate(BaseModel):
    warehouse_code: str
    sku_code: str
    sales_date: date
    quantity: int
    revenue: Optional[float] = 0.0


class WeatherRecordCreate(BaseModel):
    city: str
    weather_date: date
    weather_type: WeatherType
    temperature_avg: Optional[float] = None
    temperature_max: Optional[float] = None
    temperature_min: Optional[float] = None
    precipitation_mm: Optional[float] = 0.0
    humidity: Optional[float] = None
    wind_speed_kmh: Optional[float] = None


class SafetyStockPrediction(BaseModel):
    warehouse_id: int
    warehouse_code: str
    sku_id: int
    sku_code: str
    current_safety_stock: int
    predicted_safety_stock: int
    avg_daily_sales: float
    std_daily_sales: float
    weather_factor: float
    service_level_factor: float
    forecast_days: int
    reason: str
    needs_adjustment: bool


class SafetyStockConfigUpdate(BaseModel):
    base_safety_stock: Optional[int] = None
    forecast_days: Optional[int] = None
    service_level_factor: Optional[float] = None
    weather_sensitivity: Optional[float] = None


class SafetyStockBatchResponse(BaseModel):
    total_processed: int
    adjusted_count: int
    total_increase: int
    total_decrease: int
    predictions: List[SafetyStockPrediction] = []
    timestamp: datetime


class StockAlert(BaseModel):
    warehouse_code: str
    sku_code: str
    sku_name: str
    current_quantity: int
    available_quantity: int
    predicted_demand: float
    safety_stock: int
    days_remaining: float
    alert_level: str
    suggested_transfer: int
    reason: str