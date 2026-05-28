import math
import statistics
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from src.forecast.models import (
    SalesHistoryDB,
    SalesRecordCreate,
    SafetyStockConfigDB,
    SafetyStockConfigUpdate,
    SafetyStockPrediction,
    WeatherDataDB,
    WeatherRecordCreate,
    WeatherType,
)
from src.core.models import InventoryDB, SKUDB, WarehouseDB
from src.core.inventory_service import InventoryService


class WeatherImpactConfig:
    FACTORS = {
        WeatherType.SUNNY: 1.0,
        WeatherType.CLOUDY: 1.0,
        WeatherType.RAINY: 1.3,
        WeatherType.STORMY: 1.5,
        WeatherType.SNOWY: 1.8,
        WeatherType.HOT: 1.4,
        WeatherType.COLD: 0.9,
    }

    CATEGORY_SENSITIVITY = {
        "饮料": {"HOT": 1.8, "RAINY": 0.8},
        "方便食品": {"RAINY": 1.5, "STORMY": 2.0},
        "日用品": {"RAINY": 1.2},
        "冷冻食品": {"HOT": 0.7},
        "保暖用品": {"COLD": 2.0, "SNOWY": 2.5},
    }


class SalesDataService:
    def __init__(self, db: Session):
        self.db = db

    def record_sales(self, data: SalesRecordCreate) -> SalesHistoryDB:
        warehouse = (
            self.db.query(WarehouseDB)
            .filter(WarehouseDB.code == data.warehouse_code)
            .first()
        )
        sku = (
            self.db.query(SKUDB)
            .filter(SKUDB.sku_code == data.sku_code)
            .first()
        )
        if not warehouse or not sku:
            raise ValueError("仓库或SKU不存在")

        existing = (
            self.db.query(SalesHistoryDB)
            .filter(
                SalesHistoryDB.warehouse_id == warehouse.id,
                SalesHistoryDB.sku_id == sku.id,
                SalesHistoryDB.sales_date == data.sales_date,
            )
            .first()
        )

        if existing:
            existing.quantity += data.quantity
            existing.revenue += data.revenue or 0
        else:
            existing = SalesHistoryDB(
                warehouse_id=warehouse.id,
                sku_id=sku.id,
                sales_date=data.sales_date,
                quantity=data.quantity,
                revenue=data.revenue or 0,
            )
            self.db.add(existing)

        self.db.commit()
        self.db.refresh(existing)
        return existing

    def get_sales_history(
        self, warehouse_id: int, sku_id: int, days: int = 30
    ) -> List[SalesHistoryDB]:
        start_date = date.today() - timedelta(days=days)
        return (
            self.db.query(SalesHistoryDB)
            .filter(
                SalesHistoryDB.warehouse_id == warehouse_id,
                SalesHistoryDB.sku_id == sku_id,
                SalesHistoryDB.sales_date >= start_date,
            )
            .order_by(SalesHistoryDB.sales_date)
            .all()
        )

    def batch_record_sales(self, records: List[SalesRecordCreate]) -> int:
        count = 0
        for record in records:
            self.record_sales(record)
            count += 1
        return count


class WeatherDataService:
    def __init__(self, db: Session):
        self.db = db

    def record_weather(self, data: WeatherRecordCreate) -> WeatherDataDB:
        existing = (
            self.db.query(WeatherDataDB)
            .filter(
                WeatherDataDB.city == data.city,
                WeatherDataDB.weather_date == data.weather_date,
            )
            .first()
        )

        if existing:
            existing.weather_type = data.weather_type.value
            existing.temperature_avg = data.temperature_avg
            existing.temperature_max = data.temperature_max
            existing.temperature_min = data.temperature_min
            existing.precipitation_mm = data.precipitation_mm
            existing.humidity = data.humidity
            existing.wind_speed_kmh = data.wind_speed_kmh
        else:
            existing = WeatherDataDB(
                city=data.city,
                weather_date=data.weather_date,
                weather_type=data.weather_type.value,
                temperature_avg=data.temperature_avg,
                temperature_max=data.temperature_max,
                temperature_min=data.temperature_min,
                precipitation_mm=data.precipitation_mm,
                humidity=data.humidity,
                wind_speed_kmh=data.wind_speed_kmh,
            )
            self.db.add(existing)

        self.db.commit()
        self.db.refresh(existing)
        return existing

    def get_forecast(
        self, city: str, days: int = 7
    ) -> List[WeatherDataDB]:
        start_date = date.today()
        end_date = start_date + timedelta(days=days)
        return (
            self.db.query(WeatherDataDB)
            .filter(
                WeatherDataDB.city == city,
                WeatherDataDB.weather_date >= start_date,
                WeatherDataDB.weather_date < end_date,
            )
            .order_by(WeatherDataDB.weather_date)
            .all()
        )

    def get_weather_factor(
        self, city: str, sku_category: Optional[str] = None, days: int = 7
    ) -> float:
        forecast = self.get_forecast(city, days)
        if not forecast:
            return 1.0

        factors = []
        for w in forecast:
            base_factor = WeatherImpactConfig.FACTORS.get(
                WeatherType(w.weather_type), 1.0
            )
            if sku_category and sku_category in WeatherImpactConfig.CATEGORY_SENSITIVITY:
                cat_sensitivity = WeatherImpactConfig.CATEGORY_SENSITIVITY[sku_category]
                weather_key = w.weather_type
                if weather_key in cat_sensitivity:
                    base_factor = cat_sensitivity[weather_key]
            factors.append(base_factor)

        return statistics.mean(factors) if factors else 1.0


class SafetyStockPredictor:
    def __init__(self, db: Session):
        self.db = db
        self.sales_service = SalesDataService(db)
        self.weather_service = WeatherDataService(db)
        self.inventory_service = InventoryService(db)

    def _calculate_sales_stats(
        self, warehouse_id: int, sku_id: int, days: int = 30
    ) -> Tuple[float, float]:
        history = self.sales_service.get_sales_history(warehouse_id, sku_id, days)
        if not history:
            return 0.0, 0.0

        quantities = [h.quantity for h in history]
        if len(quantities) < 2:
            return quantities[0] if quantities else 0.0, 0.0

        mean = statistics.mean(quantities)
        std_dev = statistics.stdev(quantities)
        return mean, std_dev

    def _get_or_create_config(
        self, warehouse_id: int, sku_id: int
    ) -> SafetyStockConfigDB:
        config = (
            self.db.query(SafetyStockConfigDB)
            .filter(
                SafetyStockConfigDB.warehouse_id == warehouse_id,
                SafetyStockConfigDB.sku_id == sku_id,
            )
            .first()
        )
        if not config:
            inv = self.inventory_service.get_inventory(warehouse_id, sku_id)
            safety_stock = inv.safety_stock if inv else 10
            config = SafetyStockConfigDB(
                warehouse_id=warehouse_id,
                sku_id=sku_id,
                base_safety_stock=safety_stock,
                forecast_days=7,
                service_level_factor=1.65,
                weather_sensitivity=0.5,
            )
            self.db.add(config)
            self.db.commit()
            self.db.refresh(config)
        return config

    def update_config(
        self, warehouse_id: int, sku_id: int, data: SafetyStockConfigUpdate
    ) -> SafetyStockConfigDB:
        config = self._get_or_create_config(warehouse_id, sku_id)
        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(config, key, value)
        self.db.commit()
        self.db.refresh(config)
        return config

    def predict_single(
        self, warehouse_id: int, sku_id: int, auto_apply: bool = False
    ) -> SafetyStockPrediction:
        warehouse = (
            self.db.query(WarehouseDB)
            .filter(WarehouseDB.id == warehouse_id)
            .first()
        )
        sku = self.db.query(SKUDB).filter(SKUDB.id == sku_id).first()
        if not warehouse or not sku:
            raise ValueError("仓库或SKU不存在")

        config = self._get_or_create_config(warehouse_id, sku_id)
        inventory = self.inventory_service.get_inventory(warehouse_id, sku_id)
        current_safety = inventory.safety_stock if inventory else config.base_safety_stock

        avg_daily_sales, std_daily_sales = self._calculate_sales_stats(
            warehouse_id, sku_id, days=30
        )

        weather_factor = 1.0
        if warehouse.city:
            weather_factor = self.weather_service.get_weather_factor(
                warehouse.city, sku.category, config.forecast_days
            )
            weather_factor = 1.0 + (weather_factor - 1.0) * config.weather_sensitivity

        safety_stock = self._compute_safety_stock(
            avg_daily_sales=avg_daily_sales,
            std_daily_sales=std_daily_sales,
            service_level_factor=config.service_level_factor,
            lead_time_days=config.forecast_days,
            weather_factor=weather_factor,
            base_safety=config.base_safety_stock,
        )

        needs_adjustment = abs(safety_stock - current_safety) > max(5, current_safety * 0.1)
        reason = self._build_reason(
            avg_daily_sales, std_daily_sales, weather_factor, safety_stock, current_safety
        )

        if auto_apply and needs_adjustment:
            self.inventory_service.set_inventory(
                warehouse_id, sku_id,
                quantity=inventory.quantity if inventory else 0,
                safety_stock=safety_stock,
            )
            config.last_calculated_safety_stock = safety_stock
            config.last_calculated_at = datetime.utcnow()
            self.db.commit()

        return SafetyStockPrediction(
            warehouse_id=warehouse_id,
            warehouse_code=warehouse.code,
            sku_id=sku_id,
            sku_code=sku.sku_code,
            current_safety_stock=current_safety,
            predicted_safety_stock=safety_stock,
            avg_daily_sales=round(avg_daily_sales, 2),
            std_daily_sales=round(std_daily_sales, 2),
            weather_factor=round(weather_factor, 3),
            service_level_factor=config.service_level_factor,
            forecast_days=config.forecast_days,
            reason=reason,
            needs_adjustment=needs_adjustment,
        )

    def _compute_safety_stock(
        self,
        avg_daily_sales: float,
        std_daily_sales: float,
        service_level_factor: float,
        lead_time_days: int,
        weather_factor: float,
        base_safety: int,
    ) -> int:
        if avg_daily_sales <= 0:
            return base_safety

        demand_variation = service_level_factor * std_daily_sales * math.sqrt(lead_time_days)
        forecast_buffer = avg_daily_sales * lead_time_days * 0.3
        base_calculation = demand_variation + forecast_buffer
        adjusted = base_calculation * weather_factor
        final = max(base_safety, int(round(adjusted)))
        return final

    def _build_reason(
        self,
        avg_daily_sales: float,
        std_daily_sales: float,
        weather_factor: float,
        predicted: int,
        current: int,
    ) -> str:
        if avg_daily_sales <= 0:
            return "历史销量数据不足，使用基础安全库存"

        parts = []
        parts.append(f"日均销量{avg_daily_sales:.1f}件")
        if std_daily_sales > avg_daily_sales * 0.3:
            parts.append(f"销量波动较大(σ={std_daily_sales:.1f})")
        if weather_factor > 1.1:
            parts.append(f"天气影响系数{weather_factor:.2f}(需备货)")
        elif weather_factor < 0.9:
            parts.append(f"天气影响系数{weather_factor:.2f}(可减库存)")

        diff = predicted - current
        if diff > 0:
            parts.append(f"建议增加安全库存{diff}件")
        elif diff < 0:
            parts.append(f"建议减少安全库存{abs(diff)}件")
        else:
            parts.append("当前安全库存合理")

        return "，".join(parts)

    def predict_batch(
        self,
        warehouse_ids: Optional[List[int]] = None,
        sku_ids: Optional[List[int]] = None,
        auto_apply: bool = False,
    ) -> List[SafetyStockPrediction]:
        query = self.db.query(
            InventoryDB.warehouse_id,
            InventoryDB.sku_id,
        ).distinct()

        if warehouse_ids:
            query = query.filter(InventoryDB.warehouse_id.in_(warehouse_ids))
        if sku_ids:
            query = query.filter(InventoryDB.sku_id.in_(sku_ids))

        pairs = query.all()
        predictions = []
        for warehouse_id, sku_id in pairs:
            try:
                pred = self.predict_single(warehouse_id, sku_id, auto_apply)
                predictions.append(pred)
            except Exception:
                continue
        return predictions