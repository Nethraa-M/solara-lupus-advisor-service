import json
from datetime import date, datetime
from typing import Dict, Any, Optional, List

from src.service import db

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


def get_paginated_papers(page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> Dict[str, Any]:
    """
    Retrieve paginated research papers from database.
    """
    if page < 1:
        page = 1
    
    if page_size < 1:
        page_size = DEFAULT_PAGE_SIZE
    if page_size > MAX_PAGE_SIZE:
        page_size = MAX_PAGE_SIZE
    
    offset = (page - 1) * page_size
    
    # Fetch papers and total count from database
    papers = db.get_articles(limit=page_size, offset=offset)
    total_count = db.get_articles_count()
    
    if papers is None:
        raise Exception("Failed to get papers from database")
    
    # Process and transform papers
    papers_list = _transform_papers(papers)
    
    # Calculate total pages
    total_pages = (total_count + page_size - 1)
    
    pagination = {
        "page": page,
        "page_size": page_size,
        "total": total_count,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1
    }
    
    return {
        "papers": papers_list,
        "pagination": pagination
    }


def _transform_papers(papers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Transform raw database papers.
    """
    json_fields = ['authors', 'key_findings', 'discussion_points', 'tags', 'publication_types']
    
    papers_list = []
    for paper in papers:
        # Parse JSON fields if they are strings
        for json_field in json_fields:
            if json_field in paper and isinstance(paper[json_field], str):
                try:
                    paper[json_field] = json.loads(paper[json_field])
                except (json.JSONDecodeError, TypeError):
                    pass
        
        # Convert publication_date to ISO string
        if 'publication_date' in paper and paper['publication_date']:
            if isinstance(paper['publication_date'], (date, datetime)):
                paper['publication_date'] = paper['publication_date'].isoformat()
        
        # Remove internal timestamp fields
        paper.pop('created_at', None)
        paper.pop('updated_at', None)
        
        papers_list.append(paper)
    
    return papers_list
