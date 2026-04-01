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

### Windows
python -m venv .venv
.\.venv\Scripts\activate.bat
set PYTHONPATH=.
pip install -r requirements.txt -r test-requirements.txt
mypy --namespace-packages --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disallow-any-generics src/
set GROQ_API_KEY=GROQ_KEY 
fastapi dev src/main.py