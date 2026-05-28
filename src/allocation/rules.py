from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from src.core.models import WarehouseResponse


@dataclass
class RuleContext:
    source_warehouse: WarehouseResponse
    target_warehouse: WarehouseResponse
    sku_code: str
    quantity: int
    available_quantity: int
    distance_km: float
    unit_cost: float
    logistics_provider: Optional[str] = None
    extra: Dict = field(default_factory=dict)


@dataclass
class RuleResult:
    passed: bool
    score: float = 0.0
    reason: str = ""


class BaseRule:
    name: str = "base_rule"
    description: str = "基础规则"

    def evaluate(self, context: RuleContext) -> RuleResult:
        raise NotImplementedError


class DistanceLimitRule(BaseRule):
    name = "distance_limit"
    description = "调拨距离限制"

    def __init__(self, max_distance_km: float):
        self.max_distance_km = max_distance_km

    def evaluate(self, context: RuleContext) -> RuleResult:
        if context.distance_km <= self.max_distance_km:
            score = max(0.0, 1.0 - context.distance_km / self.max_distance_km)
            return RuleResult(passed=True, score=score, reason="距离在允许范围内")
        return RuleResult(passed=False, reason=f"距离{context.distance_km:.1f}km超出限制{self.max_distance_km}km")


class SufficientStockRule(BaseRule):
    name = "sufficient_stock"
    description = "充足库存规则"

    def __init__(self, safety_buffer_ratio: float = 0.2):
        self.safety_buffer_ratio = safety_buffer_ratio

    def evaluate(self, context: RuleContext) -> RuleResult:
        required_with_buffer = context.quantity * (1 + self.safety_buffer_ratio)
        if context.available_quantity >= required_with_buffer:
            return RuleResult(passed=True, score=1.0, reason="库存充足，含安全余量")
        if context.available_quantity >= context.quantity:
            return RuleResult(passed=True, score=0.5, reason="库存刚好满足")
        return RuleResult(passed=False, reason=f"库存不足，可用{context.available_quantity}，需求{context.quantity}")


class CostThresholdRule(BaseRule):
    name = "cost_threshold"
    description = "成本阈值规则"

    def __init__(self, max_unit_cost: float):
        self.max_unit_cost = max_unit_cost

    def evaluate(self, context: RuleContext) -> RuleResult:
        if context.unit_cost <= self.max_unit_cost:
            score = max(0.0, 1.0 - context.unit_cost / self.max_unit_cost)
            return RuleResult(passed=True, score=score, reason="成本在阈值内")
        return RuleResult(passed=False, reason=f"成本{context.unit_cost:.2f}超出阈值{self.max_unit_cost}")


class WarehouseTypeRule(BaseRule):
    name = "warehouse_type"
    description = "仓库类型规则"

    def evaluate(self, context: RuleContext) -> RuleResult:
        return RuleResult(passed=True, score=1.0, reason="仓库类型符合要求")


class RuleEngine:
    def __init__(self):
        self._rules: List[BaseRule] = []
        self._weights: Dict[str, float] = {}

    def add_rule(self, rule: BaseRule, weight: float = 1.0) -> "RuleEngine":
        self._rules.append(rule)
        self._weights[rule.name] = weight
        return self

    def evaluate(self, context: RuleContext) -> tuple[bool, float, List[str]]:
        total_score = 0.0
        total_weight = 0.0
        failed_reasons = []

        for rule in self._rules:
            result = rule.evaluate(context)
            weight = self._weights.get(rule.name, 1.0)
            total_weight += weight
            if result.passed:
                total_score += result.score * weight
            else:
                failed_reasons.append(f"[{rule.name}] {result.reason}")

        if total_weight == 0:
            return True, 0.0, []

        final_score = total_score / total_weight if not failed_reasons else 0.0
        is_passed = len(failed_reasons) == 0
        return is_passed, final_score, failed_reasons

    def evaluate_list(
        self, contexts: List[RuleContext]
    ) -> List[tuple[RuleContext, bool, float, List[str]]]:
        results = []
        for ctx in contexts:
            passed, score, reasons = self.evaluate(ctx)
            results.append((ctx, passed, score, reasons))
        return results