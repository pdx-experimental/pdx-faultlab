from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SubmitReceipt:
    operation_id: str
    decision: str
    active_version: int | None = None
    active_slot: str | None = None
    payload_sha256: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TargetStatus:
    active_version: int | None
    active_slot: str | None
    chain_valid: bool
    reconciled_state: str = ""
    uncertain_locked: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FaultOutcome:
    fault_type: str
    applied: bool
    detail: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReconcileReport:
    recovered: bool
    chain_valid: bool
    reconciled_op_id: str = ""
    reconciled_state: str = ""
    active_version: int | None = None
    active_slot: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class TargetAdapter(ABC):
    """Unified SUT adapter contract for PDX FaultLab."""

    adapter_id: str = "base-adapter"

    @abstractmethod
    def submit(self, payload: dict[str, Any], metadata: dict[str, Any]) -> SubmitReceipt:
        raise NotImplementedError

    @abstractmethod
    def status(self) -> TargetStatus:
        raise NotImplementedError

    @abstractmethod
    def inject_fault(self, fault_spec: dict[str, Any]) -> FaultOutcome:
        raise NotImplementedError

    @abstractmethod
    def reconcile(self) -> ReconcileReport:
        raise NotImplementedError
