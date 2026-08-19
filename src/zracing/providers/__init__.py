"""Result sources. One interface, one implementation today, two in phase 2."""

from zracing.providers.base import ResultsProvider
from zracing.providers.zwiftpower import ZwiftPowerProvider

__all__ = ["ResultsProvider", "ZwiftPowerProvider"]
