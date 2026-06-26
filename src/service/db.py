import os
import psycopg2
from psycopg2.extras import execute_values
from typing import List, Optional
from src.models.research_paper import ResearchPaper


def get_connection():
    """Create a database connection from DATABASE_URL"""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL not set")
        return None
    
    try:
        conn = psycopg2.connect(database_url)
        return conn
    except Exception as e:
        print(f"Failed to connect to database {e}")
        return None



def paper_exists(paper_id: str) -> bool:
    """Check if a paper already exists in the database"""
    conn = get_connection()
    if not conn:
        return False
    
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM research_papers WHERE paper_id = %s", (paper_id,))
        result = cur.fetchone()
        cur.close()
        conn.close()
        return result is not None
    except Exception as e:
        print(f"ERROR checking if paper exists: {e}")
        conn.close()
        return False


def save_paper(paper: ResearchPaper) -> bool:
    """Insert or update a single paper in the database."""
    conn = get_connection()
    if not conn:
        return False
    
    try:
        cur = conn.cursor()
        query = """
            INSERT INTO research_papers 
            (paper_id, title, url, abstract, publication_date, authors,
             publication_types, venue, citation_count, influential_citation_count, ai_summary, key_findings, 
             discussion_points, tags)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        
        cur.execute(query, (
            paper.paper_id,
            paper.title,
            paper.url,
            paper.abstract,
            paper.publication_date,
            paper.authors if paper.authors else [],
            paper.publication_types if paper.publication_types else [],
            paper.venue,
            paper.citation_count,
            paper.influential_citation_count,
            paper.ai_summary,
            paper.key_findings if paper.key_findings else [],
            paper.discussion_points if paper.discussion_points else [],
            paper.tags if paper.tags else [],
        ))
        
        conn.commit()
        cur.close()
        print(f"Saved paper: {paper.paper_id}")
        return True
        
    except Exception as e:
        print(f"ERROR saving paper {paper.paper_id}: {e}")
        conn.rollback()
        return False
    finally:
        conn.close()



def test_connection() -> bool:
    """Test if database connection works."""
    conn = get_connection()
    if conn:
        conn.close()
        print("Database connection successful")
        return True
    else:
        print("Database connection failed")
        return False


def get_articles(limit: int = 10, offset: int = 0) -> Optional[List]:
    """
    Retrieve articles from database with pagination.
    """
    conn = get_connection()
    if not conn:
        return None
    
    try:
        cur = conn.cursor()
        query = """
            SELECT * FROM research_papers
            ORDER BY publication_date DESC, influential_citation_count DESC, citation_count DESC
            LIMIT %s OFFSET %s
        """
        cur.execute(query, (limit, offset))
        
        columns = [desc[0] for desc in cur.description]
        
        results = []
        for row in cur.fetchall():
            results.append(dict(zip(columns, row)))
        
        cur.close()
        conn.close()
        return results
    except Exception as e:
        print(f"ERROR fetching articles: {e}")
        conn.close()
        return None


def get_articles_count() -> int:
    """
    Get total count of articles in database.
    """
    conn = get_connection()
    if not conn:
        return 0
    
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM research_papers")
        result = cur.fetchone()
        cur.close()
        conn.close()
        return result[0] if result else 0
    except Exception as e:
        print(f"ERROR counting articles: {e}")
        conn.close()
        return 0

