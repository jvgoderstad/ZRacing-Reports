"""The provider interface.

Defined before any fetching code, and the reason phase 2 is cheap: the rating
and Discord layers only ever see `RaceResult`, so adding ZwiftRacing means
adding an implementation here and nothing else.

`ZwiftPowerProvider` implements this in phase 1. `ZwiftRacingProvider` joins it
in phase 2 as a *supplementary* rating source, not a replacement — ZwiftPower
keeps supplying flags and power because ZwiftRacing does not carry them, and it
keeps supplying detection because not every event feeds vELO.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from zracing.models import Member, RaceDetection, RaceResult


@runtime_checkable
class ResultsProvider(Protocol):
    name: str

    def poll_members(self, members: list[Member]) -> list[RaceDetection]:
        """Return races these members appear to have finished.

        Cheap and repeatable: called every cycle for every member. Detections
        for races already stored are expected and filtered by the caller, so an
        implementation should not try to remember what it has already reported.
        """
        ...

    def fetch_result(self, race_id: str, member: Member) -> RaceResult | None:
        """Return the member's finish in one race, or None if they are not in it.

        None is meaningful: a member who was in the field earlier and is absent
        now has been removed, and the poller reads that as a DQ.
        """
        ...
