from abc import ABC, abstractmethod


class LLMClient(ABC):

    @abstractmethod
    def generate(self, messages: list) -> str:
        """Generate a response from conversation messages."""
        pass