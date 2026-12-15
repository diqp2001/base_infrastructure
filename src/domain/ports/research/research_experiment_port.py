"""Port of the research experiments repository (added 2026-12-14)."""

from abc import ABC, abstractmethod

class ResearchExperimentPort(ABC):

    @abstractmethod
    def get_by_id(self, id: int): ...

    @abstractmethod
    def get_by_name(self, name: str): ...

    @abstractmethod
    def get_all(self, include_archived: bool = False) -> list: ...

    @abstractmethod
    def add(self, entity): ...

    @abstractmethod
    def update(self, entity): ...
