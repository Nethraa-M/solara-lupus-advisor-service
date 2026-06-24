# Lupus Advisor Service

## Local Development

### MacOS

```
export PYTHONPATH=./
python3 -m venv env
source env/bin/activate
pip install -r requirements.txt -r test-requirements.txt
black src/
flake8 src/
find src -type f -name "*.py" -print0 -exec mypy --namespace-packages --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disallow-any-generics {} \;
fastapi dev src/main.py
curl http://localhost:8000/health
```

### Environment Variables
- `GROQ_API_KEY` — Groq API key
- `WEATHER_API_KEY` — WeatherAPI key
- `SEMANTIC_SCHOLAR_API_KEY` — Semantic Scholar API key 
- `DATABASE_URL` — PostgreSQL connection string
  - `DATABASE_URL=postgresql://lupus_advisor_user:password@database/lupus_advisor_db`

### Windows
python -m venv .venv
.\.venv\Scripts\activate.bat
set PYTHONPATH=.
pip install -r requirements.txt -r test-requirements.txt
mypy --namespace-packages --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disallow-any-generics src/
set GROQ_API_KEY=GROQ_KEY
set WEATHER_API_KEY=WEATHER_API_KEY
fastapi dev src/main.py

### Run fetch papers
python src\service\fetch_papers.py
