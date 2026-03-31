from dataclasses import dataclass


@dataclass
class Recommendation:
    weekly_summary: str
    daily_insights: list[str]
    general_tips: list[str]
