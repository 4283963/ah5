import tempfile
import os
import sys
sys.path.insert(0, '.')

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.database import Base
from src.core.models import WarehouseCreate, WarehouseType, SKUCreate
from src.core.warehouse_service import WarehouseService
from src.core.inventory_service import SKUService, InventoryService, InventoryOperationException
from src.allocation.models import AllocationRequest, AllocationItem
from src.allocation.allocation_service import AllocationService

tmp_dir = tempfile.mkdtemp()
db_path = os.path.join(tmp_dir, 'test_simple.db')

engine = create_engine(f'sqlite:///{db_path}', connect_args={'check_same_thread': False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

db = SessionLocal()
wh_service = WarehouseService(db)
sku_service = SKUService(db)
inv_service = InventoryService(db)

dc = wh_service.create_warehouse(WarehouseCreate(
    code='DC-TEST', name='测试中心仓', warehouse_type=WarehouseType.DC,
    province='广东', city='深圳', district='南山', address='测试地址',
    latitude=22.5431, longitude=114.0579,
))
store = wh_service.create_warehouse(WarehouseCreate(
    code='ST-TEST', name='测试门店', warehouse_type=WarehouseType.STORE,
    province='广东', city='深圳', district='福田', address='测试地址2',
    latitude=22.5431, longitude=114.1000,
))
sku = sku_service.create_sku(SKUCreate(sku_code='SKU-TEST', name='测试商品', weight_kg=0.5))
inv_service.set_inventory(dc.id, sku.id, quantity=10, safety_stock=2)

print('=== 测试1: 悲观锁防超卖 ===')
print(f'初始库存: 10件')

success = 0
fail = 0
for i in range(10):
    try:
        inv_service.reserve_stock(dc.id, sku.id, 3)
        db.commit()
        success += 1
        inv = inv_service.get_inventory(dc.id, sku.id)
        print(f'  第{i+1}次(抢3件): 成功, 可用={inv.quantity - inv.reserved_quantity}')
    except InventoryOperationException as e:
        fail += 1
        inv = inv_service.get_inventory(dc.id, sku.id)
        print(f'  第{i+1}次(抢3件): 失败 - {e.code}, 可用={inv.quantity - inv.reserved_quantity}')

inv = inv_service.get_inventory(dc.id, sku.id)
print(f'\n成功{success}次, 失败{fail}次')
print(f'最终: 总量={inv.quantity}, 已预留={inv.reserved_quantity}, 可用={inv.quantity - inv.reserved_quantity}')

if inv.reserved_quantity <= inv.quantity and inv.quantity >= 0 and inv.reserved_quantity >= 0:
    print('✅ 悲观锁防超卖测试通过')
else:
    print('❌ 悲观锁防超卖测试失败')

print()
print('=== 测试2: 调拨执行 + 物流下单一致性 ===')
inv_service.release_reserved_stock(dc.id, sku.id, 9)
inv_service.set_inventory(dc.id, sku.id, quantity=50, safety_stock=5)
inv = inv_service.get_inventory(dc.id, sku.id)
print(f'重置库存: 总量={inv.quantity}, 已预留={inv.reserved_quantity}')

alloc_service = AllocationService(db)
request = AllocationRequest(
    target_warehouse_code='ST-TEST',
    items=[AllocationItem(sku_code='SKU-TEST', required_quantity=10)]
)
plan = alloc_service.create_allocation_plan(request)
print(f'计划可行: {plan.is_feasible}, 满足率: {plan.fulfill_rate:.0%}')

orders = alloc_service.execute_allocation_plan(plan)
print(f'生成订单: {len(orders)} 张')
for order in orders:
    print(f'  {order.order_no}: {order.status.value}, 物流={order.logistics_provider}, 物流单号={order.logistics_order_no}')

inv = inv_service.get_inventory(dc.id, sku.id)
print(f'最终库存: 总量={inv.quantity}, 已预留={inv.reserved_quantity}')

total_order_qty = sum(o.quantity for o in orders if o.status.value != 'FAILED')
if inv.reserved_quantity == total_order_qty and total_order_qty > 0:
    print('✅ 库存与物流一致性测试通过')
else:
    print('❌ 库存与物流一致性测试失败')
    print(f'  预留库存={inv.reserved_quantity}, 订单总量={total_order_qty}')

print()
print('=== 测试3: 数据库CHECK约束 ===')
try:
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("""
            INSERT INTO inventories (warehouse_id, sku_id, quantity, reserved_quantity, safety_stock)
            VALUES (:wid, :sid, -5, 0, 0)
        """), {"wid": dc.id, "sid": sku.id + 999})
        conn.commit()
    print('❌ CHECK约束测试失败: 居然插入了负库存!')
except Exception as e:
    print(f'✅ CHECK约束测试通过: 负库存被正确拦截 - {type(e).__name__}')

db.close()
import shutil
shutil.rmtree(tmp_dir)

print()
print('=' * 50)
print('所有核心功能验证完成!')
print('=' * 50)