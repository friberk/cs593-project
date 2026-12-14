"""TLA+ specifications through SANY and TLC behind the `SpecChecker` port."""

from mage_infra.specs.located import TOOLS, LocatedSpecChecker, default_jar
from mage_infra.specs.tlc import TlcSpecChecker

__all__ = ["TOOLS", "LocatedSpecChecker", "TlcSpecChecker", "default_jar"]
