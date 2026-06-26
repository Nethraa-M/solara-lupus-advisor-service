import os
import json
import requests
import time
from datetime import datetime, UTC
from typing import Optional, List, Dict, Any, Mapping, cast
from src.models.research_paper import ResearchPaper
import re
from db import paper_exists, save_paper

def is_case_report(title: str, abstract: str, pub_types: List[str]) -> bool:
    """
    checks if a paper is a case report.
    """
    text = f"{title} {abstract}".lower()

    case_patterns = [
        "case report",
        "case series",
        "we report a case",
        "we present a case",
        "we observed a",
        "year-old",
    ]

    return (
        "CaseReport" in pub_types
        or any(pattern in text for pattern in case_patterns)
    )


def summarize_paper_with_groq(paper: ResearchPaper) -> Dict[str, Any]:
    """
    Summarize a research paper using Groq API.
    """
    groq_key = os.getenv("GROQ_API_KEY")
    if not groq_key:
        print("No GROQ_API_KEY found. Skipping summarization.")
        return {"error": "No API key"}
    
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {groq_key}",
        "Content-Type": "application/json",
    }
    
    prompt = f"""You are a medical research assistant specializing in lupus (systemic lupus erythematosus).

Paper Title: {paper.title}
Abstract: {paper.abstract}

Please provide:
1. SUMMARY: A 2-3 sentence plain english summary of what this research found. Use careful language: "The authors discuss" or "The research suggests" rather than stating causation as fact. For case reports, reference "this patient's condition" not general statements.
2. KEY FINDINGS: 2-3 specific, interesting findings from this paper that might not be widely known
3. DISCUSSION POINTS: 2-3 educational takeaways or points for discussion with healthcare providers. Do not provide treatment recommendations or suggest medication changes.
4. TAGS: Generate 3-5 patient-friendly tags that represent this paper's unique focus.

Tag rules:

- Use specific, medically accurate tags.
- Each tag should be 1-4 words.
- Prefer concise noun phrases rather than sentences or descriptions.
- Multi-word tags are encouraged.
- Focus on the paper's topic, organ system, treatment/intervention, biomarker, patient outcome, symptom, complication, or study type.
- Prefer tags that help patients discover related articles.
- Avoid generic tags such as: lupus, systemic lupus erythematosus, immunology, autoimmune disease
- Avoid highly technical laboratory jargon, gene names, signaling pathways, and protein complexes unless they are the primary focus of the paper.
- Avoid sentence-like tags and long phrases.
- Avoid connector words such as "and", "with", "of", "in", or "associated with" unless medically necessary.

Good examples:
- lupus nephritis
- proteinuria
- kidney damage
- B-cell therapy
- CAR-T cell therapy
- gut microbiome
- cardiovascular risk
- blood clots
- brain health
- cognitive dysfunction
- interferon-alpha
- epigenetics
- oxidative stress
- disease activity
- flare prevention
- treatment response
- clinical trial
- animal study

Bad examples:
- systemic lupus erythematosus and gut health
- lupus disease activity and microbiome
- immune system and gut bacteria
- body weight and immune system
- TRIM21-p62 axis
- cGAS-STING signaling pathway
- autophagic degradation
- Fc gamma receptor polymorphisms
- histone acetylation

Rules:
- Write for lupus patients, not doctors or researchers.
- Avoid unnecessary diagnostic or lab details unless they are central to the study.
- Focus on why this matters to patients.
- Keep discussion points short and practical.
- Do not provide medical advice.
- Do not recommend medications.
- Do not suggest changing treatment plans.
- Do not exaggerate findings.
- Clearly mention if findings are from mice, cells, datasets, or early-stage research.
- Use clear, patient-friendly language that is easy to understand while remaining scientifically accurate.
- Return only valid JSON, no markdown, no code fences, no extra text.

Format:
{{
  "summary": "...",
  "key_findings": ["...", "..."],
  "discussion_points": ["...", "..."],
  "tags": ["...", "..."]
}}

Only return valid JSON, no other text."""

    payload = {
        "model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 500,
    }
    
    try:
        print(f"Calling Groq for: {paper.title}")
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        
        data = resp.json()
        raw_content = data["choices"][0]["message"]["content"]
        
        clean_json = re.sub(r"```json|```", "", raw_content).strip()
        
        result = json.loads(clean_json)
        print(f"Summarized successfully")
        return result
        
    except requests.exceptions.Timeout:
        print(f"Timeout calling Groq API")
        return {"error": "Timeout"}
    except json.JSONDecodeError:
        print(f"Invalid JSON from Groq: {clean_json[:100]}")
        return {"error": "Invalid JSON"}
    except Exception as e:
        print(f"Error: {e}")
        return {"error": str(e)}



def search_semantic_scholar(
    query: str = '"systemic lupus erythematosus"',
    year_range: str = "2025-2026",
    open_access_only: bool = True,
    timeout: int = 10
) -> List[Dict[str, Any]]:
    """
    Bulk search Semantic Scholar for lupus papers
    """
    url = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"
    
    headers = {}
    api_key = os.getenv("SEMANTIC_SCHOLAR_API_KEY")
    if api_key:
        headers["x-api-key"] = api_key

    all_papers = []
    token = None
    page = 0
    max_retries = 3
    
    print(f"Bulk searching for '{query}' (year={year_range})...")
    
    while True:
        page += 1
        retry_count = 0
        
        while retry_count < max_retries:
            params = {
                "query": query,
                "fields": "paperId,title,url,abstract,publicationDate,authors,publicationTypes,venue,citationCount,influentialCitationCount,openAccessPdf",
                "year": year_range,
                "fieldsOfStudy": "Medicine",
                "publicationTypes": "Review,JournalArticle,ClinicalTrial,MetaAnalysis",
            }
            
            # for next page
            if token:
                params["token"] = token
            
            try:
                print(f"Fetching page {page}...")
                resp = requests.get(url, params=cast(Mapping[str, Any], params), headers=headers, timeout=timeout)
                resp.raise_for_status()
                data = resp.json()
                
                papers = data.get("data", [])
                total = data.get("total", 0)
                
                print(f"Before open access filter: {len(papers)} papers")
                
                # paper with pdf
                if open_access_only:
                    papers = [
                        p for p in papers
                        if p.get("openAccessPdf") and p["openAccessPdf"].get("url")
                    ]
                    print(f"After open access filter: {len(papers)} papers")
                
                all_papers.extend(papers)
                
                print(f"Page {page}: Got {len(papers)} papers (total so far: {len(all_papers)}/{total})")
                
                # Check for token for next page
                token = data.get("token")
                if not token:
                    print(f"No more pages. Total papers fetched: {len(all_papers)}")
                    return all_papers
                
                time.sleep(1)
                break
                
            except requests.exceptions.HTTPError as e:
                if e.response.status_code == 429:
                    retry_count += 1
                    if retry_count < max_retries:
                        wait_time = 5 * (2 ** (retry_count - 1))
                        print(f"Rate limited (429). Retrying in {wait_time}s (attempt {retry_count}/{max_retries})...")
                        time.sleep(wait_time)
                    else:
                        print(f"Rate limited (429). Max retries ({max_retries}) exceeded. Stopping.")
                        return all_papers
                else:
                    print(f"HTTP Error {e.response.status_code}: {e}")
                    return all_papers
            except Exception as e:
                print(f"Error on page {page}: {e}")
                return all_papers


def process_paper(paper_data: Dict[str, Any]) -> Optional[ResearchPaper]:
    """
    Process a single paper.
    """
    paper_id = paper_data.get("paperId")
    title = paper_data.get("title", "")
    url = paper_data.get("url", "")
    abstract = paper_data.get("abstract", "")
    pub_date = paper_data.get("publicationDate")
    authors = paper_data.get("authors", [])
    
    if not paper_id:
        print("Skipping paper with no ID")
        return None
    
    pub_types = paper_data.get("publicationTypes", [])
    
    # Filter out case reports as they not needed
    if is_case_report(title, abstract, pub_types):
        print(f"Skipping case report paper- {title}")
        return None
    
    text = f"{title} {abstract}".lower()
    
    # Lupus relevance check
    lupus_terms = [
        "lupus",
        "systemic lupus erythematosus",
        "sle",
        "lupus nephritis"
    ]
    
    if not any(term in text for term in lupus_terms):
        print(f"Skipping not lupus related - {title}")
        return None
        
    if not abstract:
        print(f"Skipping no abstract - {title}")
        return None
    
    paper = ResearchPaper(
        paper_id=paper_id,
        title=title,
        url=url,
        abstract=abstract,
        publication_date=pub_date,
        authors=[a.get("name", "") for a in authors] if authors else [],
        publication_types=pub_types if pub_types else None,
        venue=paper_data.get("venue"),
        citation_count=paper_data.get("citationCount"),
        influential_citation_count=paper_data.get("influentialCitationCount"),
    )
    
    # Groq summarization
    summary_result = summarize_paper_with_groq(paper)
    
    if "error" not in summary_result:
        paper.ai_summary = summary_result.get("summary")
        paper.key_findings = summary_result.get("key_findings", [])
        paper.discussion_points = summary_result.get("discussion_points", [])
        
        tags = summary_result.get("tags", [])
        if isinstance(tags, str):
            paper.tags = [t.strip() for t in tags.split(",")]
        else:
            paper.tags = tags
        
        time.sleep(1.0)
    
    return paper


def fetch_papers() -> List[ResearchPaper]:
    """
    Fetch papers from Semantic Scholar api and save to db.
    """
    papers_data = search_semantic_scholar()
    
    if not papers_data:
        print("No papers found.")
        return []
    
    processed_papers: List[ResearchPaper] = []
    
    print(f"\nTotal papers fetched from API: {len(papers_data)}\n")
    
    for idx, paper_data in enumerate(papers_data, 1):
        paper_id = paper_data.get("paperId")
        title = paper_data.get("title", "Unknown")
        
        print(f"{idx}. {title}")
        
        if not paper_id:
            continue
        
        if paper_exists(paper_id):
            continue
        
        paper = process_paper(paper_data)
        
        if paper:
            processed_papers.append(paper)
            save_paper(paper)
    
    print(f"Total papers from API: {len(papers_data)}")
    print(f"New papers to process: {len(processed_papers)}")
    return processed_papers


def main():
    papers = fetch_papers()
    
    for paper in papers:
        print("\n" + "-"*60)
        print(f"Paper ID: {paper.paper_id}")
        print(f"Title: {paper.title}")
        print(f"URL: {paper.url}")
        print(f"Authors: {', '.join(paper.authors)}")
        print(f"Published: {paper.publication_date}")
        print(f"Abstract: {paper.abstract}...")
        
        if paper.publication_types:
            print(f"Publication Types: {', '.join(paper.publication_types)}")
        
        if paper.venue:
            print(f"Venue: {paper.venue}")
        if paper.citation_count is not None:
            print(f"Citations: {paper.citation_count}")
        
        if paper.ai_summary:
            print(f"\n[AI SUMMARY]")
            print(f"Summary: {paper.ai_summary}")
            if paper.key_findings:
                print(f"Key Findings:")
                for finding in paper.key_findings:
                    print(f"  • {finding}")
            if paper.discussion_points:
                print(f"Discussion Points:")
                for point in paper.discussion_points:
                    print(f"  • {point}")
            if paper.tags:
                print(f"Tags: {', '.join(paper.tags)}")


if __name__ == "__main__":
    main()
