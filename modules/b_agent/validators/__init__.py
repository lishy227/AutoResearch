"""内置确定性验证器。"""

from .research import build_research_validators
from .review import register_review_validators
from .writing import register_writing_validators

def build_default_validators():
    return register_review_validators(register_writing_validators(build_research_validators()))


__all__ = [
    "build_default_validators",
    "build_research_validators",
    "register_review_validators",
    "register_writing_validators",
]
