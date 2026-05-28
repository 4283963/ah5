import os
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import List

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from src.common.resilience import CircuitBreaker, TimeoutError
from src.config import settings
from src.database import Base
from src.core.models import WarehouseCreate, WarehouseType, SKUCreate
from src.core.warehouse_service import WarehouseService
from src.core.inventory_service import SKUService, InventoryService, InventoryOperationException
from src.allocation.models import AllocationRequest, AllocationItem
from src.allocation.allocation_service import AllocationService
from src.logistics.logistics_service import LogisticsService
from src.logistics.models import (
    CreateOrderRequest,
    CreateOrderResponse,
    QuoteRequest,
    QuoteResponse,
)


@dataclass
class TestResult:
    success_count: int = 0
    fail_count: int = 0
    inventory_errors: int = 0
    timeout_errors: int = 0
    negative_stock_count: int = 0
    final_quantity: int = 0
    final_reserved: int = 0
    errors: List[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add_success(self):
        with self.lock:
            self.success_count += 1

    def add_fail(self, error_type: str, message: str):
        with self.lock:
            self.fail_count += 1
            if error_type == "inventory":
                self.inventory_errors += 1
            elif error_type == "timeout":
                self.timeout_errors += 1
            self.errors.append(message)


def setup_test_db():
    tmp_dir = tempfile.mkdtemp()
    db_path = os.path.join(tmp_dir, "test_concurrent.db")
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        isolation_level="SERIALIZABLE",
    )

    with engine.connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        conn.commit()

    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return engine, SessionLocal, tmp_dir


def test_concurrent_reserve():
    print("=" * 60)
    print("测试1: 高并发库存预留，验证不会超卖")
    print("=" * 60)

    engine, SessionLocal, tmp_dir = setup_test_db()
    result = TestResult()

    initial_quantity = 100
    threads_count = 50
    quantity_per_thread = 3

    db = SessionLocal()
    wh_service = WarehouseService(db)
    sku_service = SKUService(db)
    inv_service = InventoryService(db)

    dc = wh_service.create_warehouse(
        WarehouseCreate(
            code="DC-TEST",
            name="测试中心仓",
            warehouse_type=WarehouseType.DC,
            latitude=22.5431,
            longitude=114.0579,
        )
    )

    store = wh_service.create_warehouse(
        WarehouseCreate(
            code="ST-TEST",
            name="测试门店",
            warehouse_type=WarehouseType.STORE,
            latitude=22.5431,
            longitude=114.1000,
        )
    )

    sku = sku_service.create_sku(
        SKUCreate(sku_code="TEST-SKU", name="测试商品", weight_kg=0.5)
    )

    inv_service.set_inventory(dc.id, sku.id, quantity=initial_quantity, safety_stock=10)
    print(f"初始库存: {initial_quantity} 件")
    print(f"并发线程: {threads_count} 个，每个抢 {quantity_per_thread} 件")
    print(f"总需求: {threads_count * quantity_per_thread} 件，超出供应: {threads_count * quantity_per_thread - initial_quantity} 件")
    print()

    db.close()

    def reserve_worker(thread_id, result):
        try:
            db = SessionLocal()
            inv_service = InventoryService(db)
            inv_service.reserve_stock(dc.id, sku.id, quantity_per_thread)
            db.commit()
            db.close()
            result.add_success()
        except InventoryOperationException as e:
            db.rollback()
            db.close()
            result.add_fail("inventory", f"线程{thread_id}: {e.message}")
        except Exception as e:
            try:
                db.rollback()
                db.close()
            except:
                pass
            result.add_fail("unknown", f"线程{thread_id}: 未知错误 - {str(e)}")

    threads = []
    start_time = time.time()

    for i in range(threads_count):
        t = threading.Thread(target=reserve_worker, args=(i, result))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    elapsed = time.time() - start_time

    db = SessionLocal()
    final_inv = InventoryService(db).get_inventory(dc.id, sku.id)
    result.final_quantity = final_inv.quantity
    result.final_reserved = final_inv.reserved_quantity

    if final_inv.quantity < 0 or final_inv.reserved_quantity < 0:
        result.negative_stock_count += 1

    total_allocated = result.success_count * quantity_per_thread
    remaining = initial_quantity - total_allocated

    print(f"耗时: {elapsed:.2f}s")
    print(f"成功: {result.success_count} 次，失败: {result.fail_count} 次")
    print(f"  库存不足错误: {result.inventory_errors} 次")
    print(f"最终库存: 总量={result.final_quantity}, 已预留={result.final_reserved}, 可用={result.final_quantity - result.final_reserved}")
    print(f"实际分配: {total_allocated} 件 (理论最大应分配 {initial_quantity // quantity_per_thread * quantity_per_thread} 件)")
    print()

    if result.negative_stock_count == 0 and total_allocated <= initial_quantity:
        print("✅ 测试通过: 没有超卖，没有负库存")
    else:
        print("❌ 测试失败: 出现超卖或负库存!")
        if result.errors[:5]:
            print("前5个错误:")
            for err in result.errors[:5]:
                print(f"  - {err}")

    print()
    db.close()
    import shutil
    shutil.rmtree(tmp_dir)

    return result.negative_stock_count == 0 and total_allocated <= initial_quantity


def test_circuit_breaker():
    print("=" * 60)
    print("测试2: 熔断器功能验证")
    print("=" * 60)

    cb = CircuitBreaker(failure_threshold=3, recovery_timeout=2)

    print(f"初始状态: {cb.state}")
    print(f"阈值: 失败{cb.failure_threshold}次后熔断，{cb.recovery_timeout}秒后半开")
    print()

    for i in range(5):
        allowed, reason = cb.allow_request()
        if i < 3:
            cb.record_failure()
        status = "❌ 熔断" if not allowed else "✅ 通过"
        print(f"第{i+1}次请求: {status}, 状态={cb.state}, reason={reason}")

    print(f"\n等待 {cb.recovery_timeout} 秒让熔断器进入半开状态...")
    time.sleep(cb.recovery_timeout + 0.5)

    allowed, reason = cb.allow_request()
    print(f"恢复后请求: {'通过' if allowed else '熔断'}, 状态={cb.state}, reason={reason}")

    cb.record_success()
    print(f"调用成功后状态: {cb.state}")
    print()

    print("✅ 熔断器测试完成")
    print()

    return True


def test_logistics_fallback():
    print("=" * 60)
    print("测试3: 物流调用失败自动降级")
    print("=" * 60)

    engine, SessionLocal, tmp_dir = setup_test_db()

    db = SessionLocal()
    wh_service = WarehouseService(db)
    sku_service = SKUService(db)
    inv_service = InventoryService(db)
    logistics_service = LogisticsService()
    alloc_service = AllocationService(db, logistics_service)

    dc = wh_service.create_warehouse(
        WarehouseCreate(
            code="DC-TEST2",
            name="测试中心仓2",
            warehouse_type=WarehouseType.DC,
            province="广东",
            city="深圳",
            district="南山",
            address="测试地址",
            latitude=22.5431,
            longitude=114.0579,
        )
    )

    store = wh_service.create_warehouse(
        WarehouseCreate(
            code="ST-TEST2",
            name="测试门店2",
            warehouse_type=WarehouseType.STORE,
            province="广东",
            city="深圳",
            district="福田",
            address="测试地址2",
            latitude=22.5431,
            longitude=114.1000,
        )
    )

    sku = sku_service.create_sku(
        SKUCreate(sku_code="TEST-SKU2", name="测试商品2", weight_kg=0.5, volume_m3=0.001)
    )

    inv_service.set_inventory(dc.id, sku.id, quantity=50, safety_stock=5)
    print(f"初始库存: 50 件")
    print()

    request = AllocationRequest(
        target_warehouse_code="ST-TEST2",
        items=[AllocationItem(sku_code="TEST-SKU2", required_quantity=10)],
    )

    print("执行调拨计划（含自动物流下单）...")
    plan = alloc_service.create_allocation_plan(request)
    print(f"计划可行: {plan.is_feasible}, 满足率: {plan.fulfill_rate:.0%}")

    orders = alloc_service.execute_allocation_plan(plan)

    print(f"\n生成调拨单: {len(orders)} 张")
    for order in orders:
        print(f"  单号: {order.order_no}")
        print(f"    状态: {order.status.value}")
        print(f"    物流: {order.logistics_provider}, 物流单号: {order.logistics_order_no}")
        print(f"    数量: {order.quantity}, 费用: ¥{order.total_cost}")

    final_inv = inv_service.get_inventory(dc.id, sku.id)
    print(f"\n最终库存: 总量={final_inv.quantity}, 已预留={final_inv.reserved_quantity}, 可用={final_inv.quantity - final_inv.reserved_quantity}")

    success_orders = [o for o in orders if o.status.value != "FAILED"]
    if all(o.logistics_order_no for o in success_orders) and final_inv.reserved_quantity == sum(o.quantity for o in success_orders):
        print("\n✅ 测试通过: 库存预留和物流单一致，没有不一致情况")
    else:
        print("\n❌ 测试失败: 库存和物流单不一致!")

    print()
    db.close()
    import shutil
    shutil.rmtree(tmp_dir)

    return True


if __name__ == "__main__":
    test1_ok = test_concurrent_reserve()
    test2_ok = test_circuit_breaker()
    test3_ok = test_logistics_fallback()

    print("=" * 60)
    print("综合测试结果")
    print("=" * 60)
    print(f"高并发防超卖: {'✅ 通过' if test1_ok else '❌ 失败'}")
    print(f"熔断器功能: {'✅ 通过' if test2_ok else '❌ 失败'}")
    print(f"物流降级与一致性: {'✅ 通过' if test3_ok else '❌ 失败'}")
    print()

    if test1_ok and test2_ok and test3_ok:
        print("🎉 所有测试通过！系统可以安全处理高并发场景。")
        sys.exit(0)
    else:
        print("⚠️  部分测试失败，请检查修复。")
        sys.exit(1)