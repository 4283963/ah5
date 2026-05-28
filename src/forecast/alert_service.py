from typing import List, Optional

from sqlalchemy.orm import Session

from src.forecast.models import StockAlert
from src.forecast.safety_stock_service import SafetyStockPredictor
from src.core.models import SKUDB, WarehouseDB
from src.core.inventory_service import InventoryService


class StockAlertService:
    def __init__(self, db: Session):
        self.db = db
        self.inventory_service = InventoryService(db)
        self.predictor = SafetyStockPredictor(db)

    def check_alert(
        self, warehouse_id: int, sku_id: int
    ) -> Optional[StockAlert]:
        warehouse = (
            self.db.query(WarehouseDB)
            .filter(WarehouseDB.id == warehouse_id)
            .first()
        )
        sku = self.db.query(SKUDB).filter(SKUDB.id == sku_id).first()
        if not warehouse or not sku:
            return None

        inventory = self.inventory_service.get_inventory(warehouse_id, sku_id)
        if not inventory:
            return None

        avg_daily_sales, _ = self.predictor._calculate_sales_stats(warehouse_id, sku_id, days=30)
        available = inventory.quantity - inventory.reserved_quantity

        days_remaining = available / avg_daily_sales if avg_daily_sales > 0 else float("inf")

        if days_remaining <= 1:
            alert_level = "CRITICAL"
            suggested = max(
                inventory.safety_stock * 2,
                int(avg_daily_sales * 7),
            )
        elif days_remaining <= 3:
            alert_level = "WARNING"
            suggested = max(
                inventory.safety_stock,
                int(avg_daily_sales * 3),
            )
        elif available < inventory.safety_stock:
            alert_level = "LOW"
            suggested = inventory.safety_stock - available
        else:
            return None

        reason = self._build_alert_reason(
            alert_level, days_remaining, available, inventory.safety_stock, avg_daily_sales
        )

        return StockAlert(
            warehouse_code=warehouse.code,
            sku_code=sku.sku_code,
            sku_name=sku.name,
            current_quantity=inventory.quantity,
            available_quantity=available,
            predicted_demand=round(avg_daily_sales, 2),
            safety_stock=inventory.safety_stock,
            days_remaining=round(days_remaining, 1) if days_remaining != float("inf") else -1,
            alert_level=alert_level,
            suggested_transfer=max(0, suggested - available),
            reason=reason,
        )

    def _build_alert_reason(
        self,
        alert_level: str,
        days_remaining: float,
        available: int,
        safety_stock: int,
        avg_daily_sales: float,
    ) -> str:
        if alert_level == "CRITICAL":
            return f"库存告急！仅够销售约{days_remaining:.1f}天，建议立即补货"
        elif alert_level == "WARNING":
            return f"库存偏低，仅够销售约{days_remaining:.1f}天，建议备货"
        elif alert_level == "LOW":
            return f"库存低于安全线({available}<{safety_stock})，建议补货"
        return "库存正常"

    def get_all_alerts(
        self,
        warehouse_id: Optional[int] = None,
        min_alert_level: str = "LOW",
    ) -> List[StockAlert]:
        alert_priority = {"CRITICAL": 3, "WARNING": 2, "LOW": 1}
        min_priority = alert_priority.get(min_alert_level, 1)

        query = self.db.query(
            InventoryDB.warehouse_id,
            InventoryDB.sku_id,
        )

        if warehouse_id:
            query = query.filter(InventoryDB.warehouse_id == warehouse_id)

        inventory_pairs = query.all()
        alerts = []

        for wid, sid in inventory_pairs:
            alert = self.check_alert(wid, sid)
            if alert and alert_priority.get(alert.alert_level, 0) >= min_priority:
                alerts.append(alert)

        alerts.sort(
            key=lambda a: alert_priority.get(a.alert_level, 0),
            reverse=True,
        )
        return alerts