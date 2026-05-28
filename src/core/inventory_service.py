from typing import List, Optional

from sqlalchemy import and_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.core.models import (
    InventoryDB,
    InventoryResponse,
    InventoryUpdate,
    SKUCreate,
    SKUDB,
    SKUResponse,
    WarehouseDB,
)


class InventoryOperationException(Exception):
    def __init__(self, message: str, code: str = "INVENTORY_ERROR"):
        self.message = message
        self.code = code
        super().__init__(message)


class SKUService:
    def __init__(self, db: Session):
        self.db = db

    def create_sku(self, data: SKUCreate) -> SKUResponse:
        sku = SKUDB(**data.model_dump())
        self.db.add(sku)
        self.db.commit()
        self.db.refresh(sku)
        return SKUResponse.model_validate(sku)

    def get_sku(self, sku_id: int) -> Optional[SKUResponse]:
        sku = self.db.query(SKUDB).filter(SKUDB.id == sku_id).first()
        if sku:
            return SKUResponse.model_validate(sku)
        return None

    def get_sku_by_code(self, sku_code: str) -> Optional[SKUResponse]:
        sku = self.db.query(SKUDB).filter(SKUDB.sku_code == sku_code).first()
        if sku:
            return SKUResponse.model_validate(sku)
        return None

    def list_skus(self, category: Optional[str] = None) -> List[SKUResponse]:
        query = self.db.query(SKUDB)
        if category:
            query = query.filter(SKUDB.category == category)
        skus = query.all()
        return [SKUResponse.model_validate(s) for s in skus]


class InventoryService:
    def __init__(self, db: Session):
        self.db = db

    def _to_response(self, inventory: InventoryDB) -> InventoryResponse:
        sku = self.db.query(SKUDB).filter(SKUDB.id == inventory.sku_id).first()
        return InventoryResponse(
            id=inventory.id,
            warehouse_id=inventory.warehouse_id,
            sku_id=inventory.sku_id,
            sku_code=sku.sku_code if sku else "",
            sku_name=sku.name if sku else "",
            quantity=inventory.quantity,
            reserved_quantity=inventory.reserved_quantity,
            available_quantity=inventory.quantity - inventory.reserved_quantity,
            safety_stock=inventory.safety_stock,
        )

    def get_inventory(
        self, warehouse_id: int, sku_id: int
    ) -> Optional[InventoryResponse]:
        inventory = (
            self.db.query(InventoryDB)
            .filter(
                InventoryDB.warehouse_id == warehouse_id,
                InventoryDB.sku_id == sku_id,
            )
            .first()
        )
        if inventory:
            return self._to_response(inventory)
        return None

    def list_inventory(
        self, warehouse_id: Optional[int] = None, sku_id: Optional[int] = None
    ) -> List[InventoryResponse]:
        query = self.db.query(InventoryDB)
        if warehouse_id:
            query = query.filter(InventoryDB.warehouse_id == warehouse_id)
        if sku_id:
            query = query.filter(InventoryDB.sku_id == sku_id)
        inventories = query.all()
        return [self._to_response(inv) for inv in inventories]

    def set_inventory(
        self, warehouse_id: int, sku_id: int, quantity: int, safety_stock: int = 0
    ) -> InventoryResponse:
        inventory = (
            self.db.query(InventoryDB)
            .filter(
                InventoryDB.warehouse_id == warehouse_id,
                InventoryDB.sku_id == sku_id,
            )
            .first()
        )
        if inventory:
            inventory.quantity = quantity
            inventory.safety_stock = safety_stock
        else:
            inventory = InventoryDB(
                warehouse_id=warehouse_id,
                sku_id=sku_id,
                quantity=quantity,
                safety_stock=safety_stock,
            )
            self.db.add(inventory)
        self.db.commit()
        self.db.refresh(inventory)
        return self._to_response(inventory)

    def update_inventory(
        self, inventory_id: int, data: InventoryUpdate
    ) -> Optional[InventoryResponse]:
        inventory = (
            self.db.query(InventoryDB).filter(InventoryDB.id == inventory_id).first()
        )
        if not inventory:
            return None
        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(inventory, key, value)
        self.db.commit()
        self.db.refresh(inventory)
        return self._to_response(inventory)

    def _get_for_update(
        self, warehouse_id: int, sku_id: int
    ) -> Optional[InventoryDB]:
        inventory = (
            self.db.query(InventoryDB)
            .filter(
                InventoryDB.warehouse_id == warehouse_id,
                InventoryDB.sku_id == sku_id,
            )
            .with_for_update(skip_locked=False)
            .first()
        )
        return inventory

    def add_stock(self, warehouse_id: int, sku_id: int, quantity: int) -> Optional[InventoryResponse]:
        inventory = self._get_for_update(warehouse_id, sku_id)
        if not inventory:
            return None
        inventory.quantity += quantity
        self.db.flush()
        self.db.refresh(inventory)
        return self._to_response(inventory)

    def deduct_stock(
        self, warehouse_id: int, sku_id: int, quantity: int
    ) -> Optional[InventoryResponse]:
        inventory = self._get_for_update(warehouse_id, sku_id)
        if not inventory:
            return None
        available = inventory.quantity - inventory.reserved_quantity
        if available < quantity:
            raise InventoryOperationException(
                f"库存不足，可用{available}，需求{quantity}",
                code="INSUFFICIENT_STOCK",
            )
        inventory.quantity -= quantity
        self.db.flush()
        self.db.refresh(inventory)
        return self._to_response(inventory)

    def reserve_stock(
        self, warehouse_id: int, sku_id: int, quantity: int
    ) -> Optional[InventoryResponse]:
        inventory = self._get_for_update(warehouse_id, sku_id)
        if not inventory:
            return None
        available = inventory.quantity - inventory.reserved_quantity
        if available < quantity:
            raise InventoryOperationException(
                f"可用库存不足，可用{available}，需求{quantity}",
                code="INSUFFICIENT_AVAILABLE_STOCK",
            )
        inventory.reserved_quantity += quantity
        self.db.flush()
        self.db.refresh(inventory)
        return self._to_response(inventory)

    def release_reserved_stock(
        self, warehouse_id: int, sku_id: int, quantity: int
    ) -> Optional[InventoryResponse]:
        inventory = self._get_for_update(warehouse_id, sku_id)
        if not inventory:
            return None
        inventory.reserved_quantity = max(
            0, inventory.reserved_quantity - quantity
        )
        self.db.flush()
        self.db.refresh(inventory)
        return self._to_response(inventory)

    def check_stock_availability(
        self, warehouse_ids: List[int], sku_id: int, required_quantity: int
    ) -> dict:
        result = {}
        for wid in warehouse_ids:
            inventory = self.get_inventory(wid, sku_id)
            if inventory:
                available = inventory.quantity - inventory.reserved_quantity
                result[wid] = {
                    "available": available,
                    "total": inventory.quantity,
                    "reserved": inventory.reserved_quantity,
                    "can_fulfill": available >= required_quantity,
                    "exceeds_safety": (inventory.quantity - required_quantity) >= inventory.safety_stock,
                }
            else:
                result[wid] = {
                    "available": 0,
                    "total": 0,
                    "reserved": 0,
                    "can_fulfill": False,
                    "exceeds_safety": False,
                }
        return result