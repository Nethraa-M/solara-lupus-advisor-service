from dataclasses import dataclass
from datetime import datetime
from typing import Optional, List


@dataclass
class ResearchPaper:
    paper_id: str
    title: str
    url: str
    abstract: str
    publication_date: Optional[str]
    authors: List[str]
    
    study_type: Optional[str] = None
    publication_types: Optional[List[str]] = None
    venue: Optional[str] = None
    citation_count: Optional[int] = None
    influential_citation_count: Optional[int] = None
    
    ai_summary: Optional[str] = None
    key_findings: Optional[List[str]] = None
    discussion_points: Optional[List[str]] = None
    tags: Optional[List[str]] = None
