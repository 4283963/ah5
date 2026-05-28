from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from src.allocation.allocation_service import AllocationService
from src.allocation.models import (
    AllocationOrderResponse,
    AllocationPlan,
    AllocationRequest,
    AllocationStatus,
)
from src.common.resilience import TimeoutError
from src.config import settings
from src.core.inventory_service import (
    InventoryOperationException,
    InventoryService,
    SKUService,
)
from src.core.models import (
    InventoryResponse,
    InventoryUpdate,
    SKUCreate,
    SKUResponse,
    WarehouseCreate,
    WarehouseResponse,
    WarehouseStatus,
    WarehouseType,
    WarehouseUpdate,
)
from src.core.warehouse_service import WarehouseService
from src.database import Base, engine, get_db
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
from src.logistics.logistics_service import LogisticsService
from src.forecast.models import (
    SafetyStockBatchResponse,
    SafetyStockConfigUpdate,
    SafetyStockPrediction,
    SalesRecordCreate,
    StockAlert,
    WeatherRecordCreate,
)
from src.forecast.safety_stock_service import SafetyStockPredictor, SalesDataService, WeatherDataService
from src.forecast.alert_service import StockAlertService


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)

logistics_service = LogisticsService()


@app.exception_handler(InventoryOperationException)
async def inventory_exception_handler(request: Request, exc: InventoryOperationException):
    return JSONResponse(
        status_code=409,
        content={
            "error": "INVENTORY_OPERATION_FAILED",
            "code": exc.code,
            "message": exc.message,
        },
    )


@app.exception_handler(TimeoutError)
async def timeout_exception_handler(request: Request, exc: TimeoutError):
    return JSONResponse(
        status_code=504,
        content={
            "error": "SERVICE_TIMEOUT",
            "message": exc.message,
            "duration": getattr(exc, "duration", 0),
        },
    )


@app.get("/api/v1/logistics/health", tags=["物流对接"])
def get_logistics_health():
    return logistics_service.get_provider_health()


@app.post("/api/v1/warehouses", response_model=WarehouseResponse, tags=["仓库管理"])
def create_warehouse(data: WarehouseCreate, db: Session = Depends(get_db)):
    service = WarehouseService(db)
    return service.create_warehouse(data)


@app.get("/api/v1/warehouses", response_model=List[WarehouseResponse], tags=["仓库管理"])
def list_warehouses(
    warehouse_type: Optional[WarehouseType] = None,
    status: Optional[WarehouseStatus] = None,
    db: Session = Depends(get_db),
):
    service = WarehouseService(db)
    return service.list_warehouses(warehouse_type=warehouse_type, status=status)


@app.get("/api/v1/warehouses/{warehouse_id}", response_model=WarehouseResponse, tags=["仓库管理"])
def get_warehouse(warehouse_id: int, db: Session = Depends(get_db)):
    service = WarehouseService(db)
    warehouse = service.get_warehouse(warehouse_id)
    if not warehouse:
        raise HTTPException(status_code=404, detail="仓库不存在")
    return warehouse


@app.get("/api/v1/warehouses/code/{code}", response_model=WarehouseResponse, tags=["仓库管理"])
def get_warehouse_by_code(code: str, db: Session = Depends(get_db)):
    service = WarehouseService(db)
    warehouse = service.get_warehouse_by_code(code)
    if not warehouse:
        raise HTTPException(status_code=404, detail="仓库不存在")
    return warehouse


@app.put("/api/v1/warehouses/{warehouse_id}", response_model=WarehouseResponse, tags=["仓库管理"])
def update_warehouse(warehouse_id: int, data: WarehouseUpdate, db: Session = Depends(get_db)):
    service = WarehouseService(db)
    warehouse = service.update_warehouse(warehouse_id, data)
    if not warehouse:
        raise HTTPException(status_code=404, detail="仓库不存在")
    return warehouse


@app.delete("/api/v1/warehouses/{warehouse_id}", tags=["仓库管理"])
def delete_warehouse(warehouse_id: int, db: Session = Depends(get_db)):
    service = WarehouseService(db)
    if not service.delete_warehouse(warehouse_id):
        raise HTTPException(status_code=404, detail="仓库不存在")
    return {"message": "删除成功"}


@app.get("/api/v1/warehouses/{warehouse_id}/nearby", tags=["仓库管理"])
def get_nearby_warehouses(
    warehouse_id: int,
    max_distance_km: float = 50.0,
    warehouse_type: Optional[WarehouseType] = None,
    db: Session = Depends(get_db),
):
    service = WarehouseService(db)
    warehouse = service.get_warehouse(warehouse_id)
    if not warehouse:
        raise HTTPException(status_code=404, detail="仓库不存在")

    nearby = service.get_nearby_warehouses(
        latitude=warehouse.latitude,
        longitude=warehouse.longitude,
        max_distance_km=max_distance_km,
        warehouse_type=warehouse_type,
    )
    return [
        {
            "warehouse": wh.model_dump(),
            "distance_km": round(dist, 2),
        }
        for wh, dist in nearby
        if wh.id != warehouse_id
    ]


@app.post("/api/v1/skus", response_model=SKUResponse, tags=["SKU管理"])
def create_sku(data: SKUCreate, db: Session = Depends(get_db)):
    service = SKUService(db)
    return service.create_sku(data)


@app.get("/api/v1/skus", response_model=List[SKUResponse], tags=["SKU管理"])
def list_skus(category: Optional[str] = None, db: Session = Depends(get_db)):
    service = SKUService(db)
    return service.list_skus(category=category)


@app.get("/api/v1/skus/{sku_id}", response_model=SKUResponse, tags=["SKU管理"])
def get_sku(sku_id: int, db: Session = Depends(get_db)):
    service = SKUService(db)
    sku = service.get_sku(sku_id)
    if not sku:
        raise HTTPException(status_code=404, detail="SKU不存在")
    return sku


@app.get("/api/v1/inventories", response_model=List[InventoryResponse], tags=["库存管理"])
def list_inventory(
    warehouse_id: Optional[int] = None,
    sku_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    service = InventoryService(db)
    return service.list_inventory(warehouse_id=warehouse_id, sku_id=sku_id)


@app.get("/api/v1/inventories/{warehouse_id}/{sku_id}", response_model=InventoryResponse, tags=["库存管理"])
def get_inventory(warehouse_id: int, sku_id: int, db: Session = Depends(get_db)):
    service = InventoryService(db)
    inventory = service.get_inventory(warehouse_id, sku_id)
    if not inventory:
        raise HTTPException(status_code=404, detail="库存记录不存在")
    return inventory


@app.put("/api/v1/inventories/{warehouse_id}/{sku_id}", response_model=InventoryResponse, tags=["库存管理"])
def set_inventory(
    warehouse_id: int,
    sku_id: int,
    quantity: int,
    safety_stock: int = 0,
    db: Session = Depends(get_db),
):
    service = InventoryService(db)
    return service.set_inventory(warehouse_id, sku_id, quantity, safety_stock)


@app.post("/api/v1/allocation/plan", response_model=AllocationPlan, tags=["调拨管理"])
def create_allocation_plan(request: AllocationRequest, db: Session = Depends(get_db)):
    service = AllocationService(db, logistics_service)
    plan = service.create_allocation_plan(request)
    if not plan.is_feasible:
        raise HTTPException(status_code=400, detail="无法满足调拨需求，请检查库存和距离限制")
    return plan


@app.post("/api/v1/allocation/execute", response_model=List[AllocationOrderResponse], tags=["调拨管理"])
def execute_allocation(plan: AllocationPlan, db: Session = Depends(get_db)):
    service = AllocationService(db, logistics_service)
    orders = service.execute_allocation_plan(plan)
    return orders


@app.post("/api/v1/allocation/auto", response_model=List[AllocationOrderResponse], tags=["调拨管理"])
def auto_allocation(request: AllocationRequest, db: Session = Depends(get_db)):
    service = AllocationService(db, logistics_service)
    plan = service.create_allocation_plan(request)
    if not plan.is_feasible:
        raise HTTPException(status_code=400, detail="无法满足调拨需求")
    orders = service.execute_allocation_plan(plan)
    return orders


@app.get("/api/v1/allocation/orders", response_model=List[AllocationOrderResponse], tags=["调拨管理"])
def list_allocation_orders(
    status: Optional[AllocationStatus] = None,
    source_warehouse_id: Optional[int] = None,
    target_warehouse_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    service = AllocationService(db, logistics_service)
    return service.list_allocation_orders(
        status=status,
        source_warehouse_id=source_warehouse_id,
        target_warehouse_id=target_warehouse_id,
    )


@app.get("/api/v1/allocation/orders/{order_id}", response_model=AllocationOrderResponse, tags=["调拨管理"])
def get_allocation_order(order_id: int, db: Session = Depends(get_db)):
    service = AllocationService(db, logistics_service)
    order = service.get_allocation_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="调拨单不存在")
    return order


@app.put("/api/v1/allocation/orders/{order_id}/status", response_model=AllocationOrderResponse, tags=["调拨管理"])
def update_order_status(
    order_id: int,
    status: AllocationStatus,
    logistics_order_no: Optional[str] = None,
    db: Session = Depends(get_db),
):
    service = AllocationService(db, logistics_service)
    order = service.update_order_status(order_id, status, logistics_order_no)
    if not order:
        raise HTTPException(status_code=404, detail="调拨单不存在")
    return order


@app.post("/api/v1/logistics/quote", response_model=QuoteResponse, tags=["物流对接"])
def get_logistics_quote(request: QuoteRequest):
    return logistics_service.get_quote(request)


@app.post("/api/v1/logistics/quote/all", response_model=List[QuoteResponse], tags=["物流对接"])
def get_all_logistics_quotes(request: QuoteRequest):
    return logistics_service.get_all_quotes(request)


@app.post("/api/v1/logistics/quote/best", response_model=QuoteResponse, tags=["物流对接"])
def get_best_logistics_quote(request: QuoteRequest):
    quote = logistics_service.get_best_quote(request)
    if not quote:
        raise HTTPException(status_code=404, detail="未找到可用物流报价")
    return quote


@app.post("/api/v1/logistics/order", response_model=CreateOrderResponse, tags=["物流对接"])
def create_logistics_order(request: CreateOrderRequest):
    return logistics_service.create_order(request)


@app.post("/api/v1/logistics/order/best", response_model=CreateOrderResponse, tags=["物流对接"])
def create_order_with_best_provider(request: CreateOrderRequest):
    return logistics_service.create_order_with_best_provider(request)


@app.post("/api/v1/logistics/track", response_model=TrackOrderResponse, tags=["物流对接"])
def track_logistics_order(request: TrackOrderRequest):
    return logistics_service.track_order(request)


@app.post("/api/v1/logistics/cancel", response_model=CancelOrderResponse, tags=["物流对接"])
def cancel_logistics_order(request: CancelOrderRequest):
    return logistics_service.cancel_order(request)


@app.post("/api/v1/sales/record", tags=["销量数据"])
def record_sales(data: SalesRecordCreate, db: Session = Depends(get_db)):
    service = SalesDataService(db)
    return service.record_sales(data)


@app.post("/api/v1/sales/batch", tags=["销量数据"])
def batch_record_sales(records: list[SalesRecordCreate], db: Session = Depends(get_db)):
    service = SalesDataService(db)
    count = service.batch_record_sales(records)
    return {"recorded": count}


@app.post("/api/v1/weather/record", tags=["天气数据"])
def record_weather(data: WeatherRecordCreate, db: Session = Depends(get_db)):
    service = WeatherDataService(db)
    return service.record_weather(data)


@app.post("/api/v1/forecast/safety-stock/{warehouse_id}/{sku_id}", response_model=SafetyStockPrediction, tags=["安全库存预测"])
def predict_safety_stock(
    warehouse_id: int,
    sku_id: int,
    auto_apply: bool = False,
    db: Session = Depends(get_db),
):
    predictor = SafetyStockPredictor(db)
    return predictor.predict_single(warehouse_id, sku_id, auto_apply)


@app.put("/api/v1/forecast/safety-stock/{warehouse_id}/{sku_id}/config", tags=["安全库存预测"])
def update_safety_stock_config(
    warehouse_id: int,
    sku_id: int,
    data: SafetyStockConfigUpdate,
    db: Session = Depends(get_db),
):
    predictor = SafetyStockPredictor(db)
    return predictor.update_config(warehouse_id, sku_id, data)


@app.post("/api/v1/forecast/safety-stock/batch", response_model=SafetyStockBatchResponse, tags=["安全库存预测"])
def batch_predict_safety_stock(
    warehouse_ids: Optional[list[int]] = None,
    sku_ids: Optional[list[int]] = None,
    auto_apply: bool = True,
    db: Session = Depends(get_db),
):
    from datetime import datetime
    predictor = SafetyStockPredictor(db)
    predictions = predictor.predict_batch(warehouse_ids, sku_ids, auto_apply)

    adjusted = [p for p in predictions if p.needs_adjustment]
    total_increase = sum(max(0, p.predicted_safety_stock - p.current_safety_stock) for p in adjusted)
    total_decrease = sum(max(0, p.current_safety_stock - p.predicted_safety_stock) for p in adjusted)

    return SafetyStockBatchResponse(
        total_processed=len(predictions),
        adjusted_count=len(adjusted),
        total_increase=total_increase,
        total_decrease=total_decrease,
        predictions=predictions,
        timestamp=datetime.utcnow(),
    )


@app.get("/api/v1/alerts/stock", response_model=list[StockAlert], tags=["库存预警"])
def get_stock_alerts(
    warehouse_id: Optional[int] = None,
    min_alert_level: str = "LOW",
    db: Session = Depends(get_db),
):
    service = StockAlertService(db)
    return service.get_all_alerts(warehouse_id, min_alert_level)


@app.get("/api/v1/alerts/stock/{warehouse_id}/{sku_id}", response_model=StockAlert, tags=["库存预警"])
def check_single_stock_alert(warehouse_id: int, sku_id: int, db: Session = Depends(get_db)):
    service = StockAlertService(db)
    alert = service.check_alert(warehouse_id, sku_id)
    if not alert:
        raise HTTPException(status_code=404, detail="无库存预警")
    return alert


@app.get("/api/v1/health", tags=["系统"])
def health_check():
    return {"status": "ok", "app": settings.app_name}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.main:app", host="0.0.0.0", port=8000, reload=True)