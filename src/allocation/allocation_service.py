import logging
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.allocation.models import (
    AllocationOrderDB,
    AllocationOrderResponse,
    AllocationPlan,
    AllocationPlanItem,
    AllocationRequest,
    AllocationStatus,
    SingleAllocation,
)
from src.allocation.optimizer import CostOptimizer
from src.allocation.rules import (
    CostThresholdRule,
    DistanceLimitRule,
    RuleEngine,
    SufficientStockRule,
)
from src.common.resilience import TimeoutError
from src.config import settings
from src.core.inventory_service import InventoryOperationException, InventoryService
from src.core.models import SKUDB, WarehouseDB
from src.core.warehouse_service import WarehouseService
from src.forecast.alert_service import StockAlertService
from src.forecast.safety_stock_service import SafetyStockPredictor
from src.logistics.logistics_service import LogisticsService
from src.logistics.models import (
    CreateOrderRequest,
    ShippingAddress,
    ShippingItem,
)

logger = logging.getLogger(__name__)


class AllocationService:
    def __init__(self, db: Session, logistics_service: Optional[LogisticsService] = None):
        self.db = db
        self.warehouse_service = WarehouseService(db)
        self.inventory_service = InventoryService(db)
        self.logistics_service = logistics_service or LogisticsService()
        self.rule_engine = self._build_rule_engine()
        self.optimizer = CostOptimizer(
            rule_engine=self.rule_engine,
            cost_weight=settings.allocation_cost_weight,
            distance_weight=settings.allocation_distance_weight,
        )
        self.safety_stock_predictor = SafetyStockPredictor(db)
        self.alert_service = StockAlertService(db)

    def _build_rule_engine(self) -> RuleEngine:
        engine = RuleEngine()
        engine.add_rule(
            DistanceLimitRule(max_distance_km=settings.allocation_max_distance_km),
            weight=0.4,
        )
        engine.add_rule(
            SufficientStockRule(safety_buffer_ratio=0.1),
            weight=0.3,
        )
        return engine

    def _generate_order_no(self) -> str:
        timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        random_str = uuid.uuid4().hex[:6].upper()
        return f"ALLO{timestamp}{random_str}"

    def _get_sku_id_by_code(self, sku_code: str) -> Optional[int]:
        sku = self.db.query(SKUDB).filter(SKUDB.sku_code == sku_code).first()
        return sku.id if sku else None

    def _find_candidates(
        self,
        target_warehouse: WarehouseDB,
        sku_id: int,
        quantity: int,
    ) -> List[Tuple[WarehouseDB, dict, float]]:
        nearby = self.warehouse_service.get_nearby_warehouses(
            latitude=target_warehouse.latitude,
            longitude=target_warehouse.longitude,
            max_distance_km=settings.allocation_max_distance_km,
        )

        candidates = []
        for source_wh, distance in nearby:
            if source_wh.id == target_warehouse.id:
                continue

            inventory = self.inventory_service.get_inventory(
                source_wh.id, sku_id
            )
            if not inventory:
                continue

            available = inventory.quantity - inventory.reserved_quantity
            if available <= 0:
                continue

            est_cost = self._estimate_cost(
                source_wh, target_warehouse, distance, quantity
            )

            candidates.append(
                (
                    source_wh,
                    {
                        "available": available,
                        "inventory": inventory,
                        "estimated_cost": est_cost,
                        "logistics_provider": "SF",
                    },
                    distance,
                )
            )

        return candidates

    def _estimate_cost(
        self,
        source_wh: WarehouseDB,
        target_wh: WarehouseDB,
        distance_km: float,
        quantity: int,
    ) -> float:
        base_cost = 5.0
        per_km_cost = 0.8
        per_unit_cost = 0.5

        cost = base_cost + distance_km * per_km_cost + quantity * per_unit_cost
        return round(cost, 2)

    def create_allocation_plan(
        self, request: AllocationRequest
    ) -> AllocationPlan:
        target_wh = self.warehouse_service.get_warehouse_by_code(
            request.target_warehouse_code
        )
        if not target_wh:
            return AllocationPlan(
                request_id=str(uuid.uuid4()),
                target_warehouse_code=request.target_warehouse_code,
                target_warehouse_id=0,
                is_feasible=False,
            )

        stock_alerts = []
        safety_stock_adjustments = []

        for item in request.items:
            sku_id = self._get_sku_id_by_code(item.sku_code)
            if not sku_id:
                continue

            try:
                prediction = self.safety_stock_predictor.predict_single(
                    target_wh.id, sku_id, auto_apply=True
                )
                if prediction.needs_adjustment:
                    safety_stock_adjustments.append(prediction.model_dump())
            except Exception as e:
                logger.debug(f"安全库存预测失败: {str(e)}")

            try:
                alert = self.alert_service.check_alert(target_wh.id, sku_id)
                if alert:
                    stock_alerts.append(alert.model_dump())
            except Exception as e:
                logger.debug(f"库存预警检查失败: {str(e)}")

        sku_requests = []
        sku_candidates = {}

        for item in request.items:
            sku_id = self._get_sku_id_by_code(item.sku_code)
            if not sku_id:
                continue

            sku_requests.append((sku_id, item.sku_code, item.required_quantity))

            candidates = self._find_candidates(
                target_warehouse=target_wh,
                sku_id=sku_id,
                quantity=item.required_quantity,
            )
            sku_candidates[item.sku_code] = candidates

        allocations_map = self.optimizer.optimize_multi_sku(
            target_warehouse=target_wh,
            sku_requests=sku_requests,
            sku_candidates=sku_candidates,
        )

        plan_items = []
        total_cost = 0.0
        total_fulfilled = 0
        total_requested = 0

        for item in request.items:
            sku_id = self._get_sku_id_by_code(item.sku_code)
            if not sku_id:
                continue

            allocations = allocations_map.get(item.sku_code, [])
            allocated_qty = sum(a.quantity for a in allocations)
            sku_total_cost = sum(a.quantity * a.unit_cost for a in allocations)

            plan_items.append(
                AllocationPlanItem(
                    sku_code=item.sku_code,
                    sku_id=sku_id,
                    requested_quantity=item.required_quantity,
                    allocated_quantity=allocated_qty,
                    allocations=allocations,
                    sku_total_cost=sku_total_cost,
                )
            )

            total_cost += sku_total_cost
            total_fulfilled += allocated_qty
            total_requested += item.required_quantity

        fulfill_rate = (
            total_fulfilled / total_requested if total_requested > 0 else 0.0
        )
        is_feasible = fulfill_rate >= settings.allocation_min_fulfill_rate

        return AllocationPlan(
            request_id=str(uuid.uuid4()),
            target_warehouse_code=request.target_warehouse_code,
            target_warehouse_id=target_wh.id,
            items=plan_items,
            total_cost=round(total_cost, 2),
            total_fulfilled=total_fulfilled,
            total_requested=total_requested,
            fulfill_rate=round(fulfill_rate, 4),
            is_feasible=is_feasible,
            stock_alerts=stock_alerts,
            safety_stock_adjustments=safety_stock_adjustments,
        )

    def _build_shipping_request(
        self,
        order_db: AllocationOrderDB,
        sku_code: str,
        sku_name: str,
        weight_kg: float,
        volume_m3: float,
    ) -> CreateOrderRequest:
        src_wh = self.warehouse_service.get_warehouse(order_db.source_warehouse_id)
        tgt_wh = self.warehouse_service.get_warehouse(order_db.target_warehouse_id)

        return CreateOrderRequest(
            provider=order_db.logistics_provider or "SF",
            order_no=order_db.order_no,
            sender=ShippingAddress(
                name=src_wh.name if src_wh else "仓库",
                phone="000-0000-0000",
                province=src_wh.province if src_wh else "",
                city=src_wh.city if src_wh else "",
                district=src_wh.district if src_wh else "",
                address=src_wh.address if src_wh else "",
                latitude=src_wh.latitude if src_wh else None,
                longitude=src_wh.longitude if src_wh else None,
            ),
            receiver=ShippingAddress(
                name=tgt_wh.name if tgt_wh else "门店",
                phone="000-0000-0000",
                province=tgt_wh.province if tgt_wh else "",
                city=tgt_wh.city if tgt_wh else "",
                district=tgt_wh.district if tgt_wh else "",
                address=tgt_wh.address if tgt_wh else "",
                latitude=tgt_wh.latitude if tgt_wh else None,
                longitude=tgt_wh.longitude if tgt_wh else None,
            ),
            items=[
                ShippingItem(
                    sku_code=sku_code,
                    sku_name=sku_name,
                    quantity=order_db.quantity,
                    weight_kg=weight_kg,
                    volume_m3=volume_m3,
                )
            ],
            remark=f"调拨单: {order_db.order_no}",
        )

    def execute_allocation_plan(self, plan: AllocationPlan) -> List[AllocationOrderResponse]:
        orders = []
        sku_cache = {}

        for item in plan.items:
            sku = self.db.query(SKUDB).filter(SKUDB.id == item.sku_id).first()
            sku_cache[item.sku_id] = sku

        for item in plan.items:
            for alloc in item.allocations:
                sku = sku_cache.get(item.sku_id)
                try:
                    order_no = self._generate_order_no()
                    order = AllocationOrderDB(
                        order_no=order_no,
                        source_warehouse_id=alloc.source_warehouse_id,
                        target_warehouse_id=plan.target_warehouse_id,
                        sku_id=item.sku_id,
                        quantity=alloc.quantity,
                        unit_cost=alloc.unit_cost,
                        total_cost=alloc.quantity * alloc.unit_cost,
                        logistics_provider=alloc.logistics_provider,
                        status=AllocationStatus.PENDING.value,
                        priority=0,
                        reason="自动调拨",
                    )
                    self.db.add(order)
                    self.db.flush()

                    try:
                        self.inventory_service.reserve_stock(
                            warehouse_id=alloc.source_warehouse_id,
                            sku_id=item.sku_id,
                            quantity=alloc.quantity,
                        )
                    except InventoryOperationException as e:
                        logger.warning(
                            f"库存预留失败，订单 {order_no}: {e.message}"
                        )
                        self.db.rollback()
                        order.status = AllocationStatus.FAILED.value
                        order.reason = f"库存预留失败: {e.message}"
                        self.db.add(order)
                        self.db.commit()
                        orders.append(self._to_response(order))
                        continue

                    try:
                        weight_kg = sku.weight_kg if sku else 0.1
                        volume_m3 = sku.volume_m3 if sku else 0.001
                        sku_code = sku.sku_code if sku else item.sku_code
                        sku_name = sku.name if sku else item.sku_code

                        shipping_request = self._build_shipping_request(
                            order, sku_code, sku_name, weight_kg, volume_m3
                        )

                        shipping_response = self.logistics_service.create_order_with_fallback(
                            shipping_request
                        )

                        if not shipping_response.success:
                            raise TimeoutError(
                                f"物流下单失败: {shipping_response.message}",
                                0,
                            )

                        order.logistics_order_no = shipping_response.logistics_order_no
                        order.logistics_provider = shipping_response.provider.value
                        order.status = AllocationStatus.APPROVED.value
                        order.reason = "物流下单成功"

                        self.db.commit()
                        self.db.refresh(order)
                        orders.append(self._to_response(order))

                    except (TimeoutError, Exception) as e:
                        logger.error(
                            f"物流下单失败，回滚库存，订单 {order_no}: {str(e)}"
                        )
                        try:
                            self.inventory_service.release_reserved_stock(
                                warehouse_id=alloc.source_warehouse_id,
                                sku_id=item.sku_id,
                                quantity=alloc.quantity,
                            )
                        except Exception as release_err:
                            logger.error(
                                f"库存释放失败，需要人工补偿，订单 {order_no}: {str(release_err)}"
                            )

                        self.db.rollback()
                        order.status = AllocationStatus.FAILED.value
                        order.reason = f"物流下单失败: {str(e)}"
                        order.logistics_order_no = None
                        self.db.add(order)
                        self.db.commit()
                        orders.append(self._to_response(order))

                except Exception as e:
                    logger.exception(f"处理调拨单时发生未知错误: {str(e)}")
                    self.db.rollback()
                    raise

        return orders

    def get_allocation_order(
        self, order_id: int
    ) -> Optional[AllocationOrderResponse]:
        order = (
            self.db.query(AllocationOrderDB)
            .filter(AllocationOrderDB.id == order_id)
            .first()
        )
        if not order:
            return None
        return self._to_response(order)

    def list_allocation_orders(
        self,
        status: Optional[AllocationStatus] = None,
        source_warehouse_id: Optional[int] = None,
        target_warehouse_id: Optional[int] = None,
    ) -> List[AllocationOrderResponse]:
        query = self.db.query(AllocationOrderDB)
        if status:
            query = query.filter(AllocationOrderDB.status == status.value)
        if source_warehouse_id:
            query = query.filter(
                AllocationOrderDB.source_warehouse_id == source_warehouse_id
            )
        if target_warehouse_id:
            query = query.filter(
                AllocationOrderDB.target_warehouse_id == target_warehouse_id
            )
        orders = query.order_by(AllocationOrderDB.created_at.desc()).all()
        return [self._to_response(o) for o in orders]

    def update_order_status(
        self, order_id: int, status: AllocationStatus, logistics_order_no: Optional[str] = None
    ) -> Optional[AllocationOrderResponse]:
        order = (
            self.db.query(AllocationOrderDB)
            .filter(AllocationOrderDB.id == order_id)
            .first()
        )
        if not order:
            return None

        order.status = status.value
        if logistics_order_no:
            order.logistics_order_no = logistics_order_no

        if status == AllocationStatus.DELIVERED:
            self.inventory_service.release_reserved_stock(
                warehouse_id=order.source_warehouse_id,
                sku_id=order.sku_id,
                quantity=order.quantity,
            )
            self.inventory_service.deduct_stock(
                warehouse_id=order.source_warehouse_id,
                sku_id=order.sku_id,
                quantity=order.quantity,
            )
            self.inventory_service.add_stock(
                warehouse_id=order.target_warehouse_id,
                sku_id=order.sku_id,
                quantity=order.quantity,
            )
        elif status == AllocationStatus.CANCELLED:
            self.inventory_service.release_reserved_stock(
                warehouse_id=order.source_warehouse_id,
                sku_id=order.sku_id,
                quantity=order.quantity,
            )

        self.db.commit()
        self.db.refresh(order)
        return self._to_response(order)

    def _to_response(self, order: AllocationOrderDB) -> AllocationOrderResponse:
        src_wh = self.warehouse_service.get_warehouse(order.source_warehouse_id)
        tgt_wh = self.warehouse_service.get_warehouse(order.target_warehouse_id)
        sku = self.db.query(SKUDB).filter(SKUDB.id == order.sku_id).first()

        return AllocationOrderResponse(
            id=order.id,
            order_no=order.order_no,
            source_warehouse_id=order.source_warehouse_id,
            source_warehouse_code=src_wh.code if src_wh else "",
            target_warehouse_id=order.target_warehouse_id,
            target_warehouse_code=tgt_wh.code if tgt_wh else "",
            sku_id=order.sku_id,
            sku_code=sku.sku_code if sku else "",
            quantity=order.quantity,
            unit_cost=order.unit_cost,
            total_cost=order.total_cost,
            logistics_provider=order.logistics_provider,
            logistics_order_no=order.logistics_order_no,
            status=AllocationStatus(order.status),
            priority=order.priority,
            reason=order.reason,
            created_at=order.created_at,
        )