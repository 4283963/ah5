from typing import List, Optional

from geopy.distance import geodesic
from sqlalchemy.orm import Session

from src.core.models import (
    WarehouseCreate,
    WarehouseDB,
    WarehouseResponse,
    WarehouseStatus,
    WarehouseType,
    WarehouseUpdate,
)


class WarehouseService:
    def __init__(self, db: Session):
        self.db = db

    def create_warehouse(self, data: WarehouseCreate) -> WarehouseResponse:
        warehouse = WarehouseDB(**data.model_dump())
        self.db.add(warehouse)
        self.db.commit()
        self.db.refresh(warehouse)
        return WarehouseResponse.model_validate(warehouse)

    def get_warehouse(self, warehouse_id: int) -> Optional[WarehouseResponse]:
        warehouse = self.db.query(WarehouseDB).filter(
            WarehouseDB.id == warehouse_id
        ).first()
        if warehouse:
            return WarehouseResponse.model_validate(warehouse)
        return None

    def get_warehouse_by_code(self, code: str) -> Optional[WarehouseResponse]:
        warehouse = self.db.query(WarehouseDB).filter(
            WarehouseDB.code == code
        ).first()
        if warehouse:
            return WarehouseResponse.model_validate(warehouse)
        return None

    def list_warehouses(
        self,
        warehouse_type: Optional[WarehouseType] = None,
        status: Optional[WarehouseStatus] = None,
    ) -> List[WarehouseResponse]:
        query = self.db.query(WarehouseDB)
        if warehouse_type:
            query = query.filter(WarehouseDB.warehouse_type == warehouse_type.value)
        if status:
            query = query.filter(WarehouseDB.status == status.value)
        warehouses = query.all()
        return [WarehouseResponse.model_validate(w) for w in warehouses]

    def update_warehouse(
        self, warehouse_id: int, data: WarehouseUpdate
    ) -> Optional[WarehouseResponse]:
        warehouse = self.db.query(WarehouseDB).filter(
            WarehouseDB.id == warehouse_id
        ).first()
        if not warehouse:
            return None
        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(warehouse, key, value)
        self.db.commit()
        self.db.refresh(warehouse)
        return WarehouseResponse.model_validate(warehouse)

    def delete_warehouse(self, warehouse_id: int) -> bool:
        warehouse = self.db.query(WarehouseDB).filter(
            WarehouseDB.id == warehouse_id
        ).first()
        if not warehouse:
            return False
        self.db.delete(warehouse)
        self.db.commit()
        return True

    @staticmethod
    def calculate_distance(
        lat1: float, lon1: float, lat2: float, lon2: float
    ) -> float:
        coords_1 = (lat1, lon1)
        coords_2 = (lat2, lon2)
        return geodesic(coords_1, coords_2).kilometers

    def get_nearby_warehouses(
        self,
        latitude: float,
        longitude: float,
        max_distance_km: float,
        warehouse_type: Optional[WarehouseType] = None,
    ) -> List[tuple[WarehouseResponse, float]]:
        query = self.db.query(WarehouseDB).filter(
            WarehouseDB.status == WarehouseStatus.ACTIVE.value
        )
        if warehouse_type:
            query = query.filter(WarehouseDB.warehouse_type == warehouse_type.value)

        warehouses = query.all()
        results = []
        for w in warehouses:
            distance = self.calculate_distance(latitude, longitude, w.latitude, w.longitude)
            if distance <= max_distance_km:
                results.append((WarehouseResponse.model_validate(w), distance))

        results.sort(key=lambda x: x[1])
        return results