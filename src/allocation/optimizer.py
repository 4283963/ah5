import heapq
from itertools import combinations
from typing import Dict, List, Optional, Tuple

from src.allocation.models import SingleAllocation
from src.allocation.rules import RuleContext, RuleEngine
from src.core.models import WarehouseResponse


class CostOptimizer:
    def __init__(
        self,
        rule_engine: RuleEngine,
        cost_weight: float = 0.6,
        distance_weight: float = 0.4,
    ):
        self.rule_engine = rule_engine
        self.cost_weight = cost_weight
        self.distance_weight = distance_weight

    def compute_composite_score(
        self,
        unit_cost: float,
        distance_km: float,
        rule_score: float,
        min_cost: float = 0.0,
        max_cost: float = 1.0,
        min_distance: float = 0.0,
        max_distance: float = 1.0,
    ) -> float:
        cost_range = max_cost - min_cost if max_cost > min_cost else 1.0
        dist_range = max_distance - min_distance if max_distance > min_distance else 1.0

        normalized_cost = (unit_cost - min_cost) / cost_range
        normalized_distance = (distance_km - min_distance) / dist_range

        composite = (
            self.cost_weight * normalized_cost
            + self.distance_weight * normalized_distance
        ) * rule_score

        return composite

    def optimize_single_sku(
        self,
        target_warehouse: WarehouseResponse,
        sku_id: int,
        sku_code: str,
        requested_quantity: int,
        candidates: List[Tuple[WarehouseResponse, Dict, float]],
    ) -> List[SingleAllocation]:
        valid_candidates = []
        for source_wh, inventory_info, distance_km in candidates:
            unit_cost = inventory_info.get("estimated_cost", 999.0)
            available = inventory_info["available"]

            ctx = RuleContext(
                source_warehouse=source_wh,
                target_warehouse=target_warehouse,
                sku_code=sku_code,
                quantity=min(requested_quantity, available),
                available_quantity=available,
                distance_km=distance_km,
                unit_cost=unit_cost,
                logistics_provider=inventory_info.get("logistics_provider"),
            )

            passed, rule_score, _ = self.rule_engine.evaluate(ctx)
            if passed:
                valid_candidates.append(
                    {
                        "source": source_wh,
                        "inventory": inventory_info,
                        "distance": distance_km,
                        "unit_cost": unit_cost,
                        "rule_score": rule_score,
                        "available": available,
                    }
                )

        if not valid_candidates:
            return []

        all_costs = [c["unit_cost"] for c in valid_candidates]
        all_distances = [c["distance"] for c in valid_candidates]
        min_cost, max_cost = min(all_costs), max(all_costs)
        min_dist, max_dist = min(all_distances), max(all_distances)

        for c in valid_candidates:
            c["composite"] = self.compute_composite_score(
                unit_cost=c["unit_cost"],
                distance_km=c["distance"],
                rule_score=c["rule_score"],
                min_cost=min_cost,
                max_cost=max_cost,
                min_distance=min_dist,
                max_distance=max_dist,
            )

        valid_candidates.sort(key=lambda x: x["composite"])

        allocations = []
        remaining = requested_quantity
        for c in valid_candidates:
            if remaining <= 0:
                break
            take = min(c["available"], remaining)
            if take > 0:
                allocations.append(
                    SingleAllocation(
                        source_warehouse_code=c["source"].code,
                        source_warehouse_id=c["source"].id,
                        quantity=take,
                        unit_cost=c["unit_cost"],
                        distance_km=c["distance"],
                        logistics_provider=c["inventory"].get("logistics_provider", ""),
                    )
                )
                remaining -= take

        return allocations

    def optimize_multi_sku(
        self,
        target_warehouse: WarehouseResponse,
        sku_requests: List[Tuple[int, str, int]],
        sku_candidates: Dict[str, List[Tuple[WarehouseResponse, Dict, float]]],
    ) -> Dict[str, List[SingleAllocation]]:
        result = {}
        for sku_id, sku_code, requested_quantity in sku_requests:
            candidates = sku_candidates.get(sku_code, [])
            allocations = self.optimize_single_sku(
                target_warehouse=target_warehouse,
                sku_id=sku_id,
                sku_code=sku_code,
                requested_quantity=requested_quantity,
                candidates=candidates,
            )
            result[sku_code] = allocations
        return result