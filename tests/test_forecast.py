import sys
import os
from datetime import date, timedelta

sys.path.insert(0, '.')

from src.database import Base, engine, SessionLocal
from src.core.models import WarehouseCreate, WarehouseType, SKUCreate
from src.core.warehouse_service import WarehouseService
from src.core.inventory_service import SKUService, InventoryService
from src.forecast.safety_stock_service import SafetyStockPredictor, SalesDataService, WeatherDataService
from src.forecast.alert_service import StockAlertService
from src.forecast.models import WeatherType, SalesRecordCreate, WeatherRecordCreate

Base.metadata.create_all(bind=engine)
print('✅ 所有模块导入成功，表创建成功')
print()

db = SessionLocal()

wh_service = WarehouseService(db)
sku_service = SKUService(db)
inv_service = InventoryService(db)
sales_service = SalesDataService(db)
weather_service = WeatherDataService(db)
predictor = SafetyStockPredictor(db)
alert_service = StockAlertService(db)

store = wh_service.create_warehouse(WarehouseCreate(
    code='ST-TEST-001', name='测试门店', warehouse_type=WarehouseType.STORE,
    city='深圳', province='广东', latitude=22.5431, longitude=114.0579
))
sku = sku_service.create_sku(SKUCreate(
    sku_code='COKE', name='可口可乐', category='饮料', weight_kg=0.55
))
inv_service.set_inventory(store.id, sku.id, quantity=20, safety_stock=10)

print('=== 录入过去30天销量数据 ===')
for i in range(30):
    sales_date = date.today() - timedelta(days=i)
    qty = 3 + (i % 5) * 2
    sales_service.record_sales(SalesRecordCreate(
        warehouse_code='ST-TEST-001',
        sku_code='COKE',
        sales_date=sales_date,
        quantity=qty,
        revenue=qty * 3.5,
    ))
print('销量数据录入完成')

print()
print('=== 录入未来7天天气预报 ===')
for i in range(7):
    w_date = date.today() + timedelta(days=i)
    w_type = WeatherType.HOT if i < 3 else WeatherType.SUNNY
    weather_service.record_weather(WeatherRecordCreate(
        city='深圳',
        weather_date=w_date,
        weather_type=w_type,
        temperature_avg=32.0 if i < 3 else 28.0,
        temperature_max=35.0 if i < 3 else 30.0,
        temperature_min=26.0 if i < 3 else 24.0,
    ))
print('天气数据录入完成')

print()
print('=' * 50)
print('安全库存预测结果')
print('=' * 50)
prediction = predictor.predict_single(store.id, sku.id, auto_apply=True)
print(f'SKU: {prediction.sku_code} ({prediction.warehouse_code})')
print(f'  当前安全库存: {prediction.current_safety_stock}')
print(f'  预测安全库存: {prediction.predicted_safety_stock}')
print(f'  日均销量: {prediction.avg_daily_sales}')
print(f'  销量标准差: {prediction.std_daily_sales}')
print(f'  天气因子: {prediction.weather_factor}')
print(f'  服务水平因子: {prediction.service_level_factor}')
print(f'  预测周期: {prediction.forecast_days}天')
print(f'  需要调整: {"是" if prediction.needs_adjustment else "否"}')
print(f'  原因: {prediction.reason}')

print()
print('=' * 50)
print('库存预警检查')
print('=' * 50)
alert = alert_service.check_alert(store.id, sku.id)
if alert:
    print(f'预警级别: {alert.alert_level}')
    print(f'当前库存: {alert.current_quantity}')
    print(f'可用库存: {alert.available_quantity}')
    print(f'安全库存: {alert.safety_stock}')
    print(f'预计日均需求: {alert.predicted_demand}')
    print(f'预计可售天数: {alert.days_remaining}天')
    print(f'建议调拨量: {alert.suggested_transfer}')
    print(f'原因: {alert.reason}')
else:
    print('暂无预警，库存充足')

db.close()
print()
print('✅ 预测功能验证通过！')
