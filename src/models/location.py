from dataclasses import dataclass
from typing import Optional


@dataclass
class Location:
    latitude: float
    longitude: float
    uv_sensitivity: Optional[int] = None
    cold_threshold: Optional[int] = None
    heat_threshold: Optional[int] = None
