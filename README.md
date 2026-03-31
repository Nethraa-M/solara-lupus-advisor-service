# Lupus Advisor Service

## Local Development

### MacOS

```
python3 -m venv env
source env/bin/activate
pip install -r requirements.txt -r test-requirements.txt
black src/
flake8 src/
mypy --namespace-packages --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disallow-any-generics src/
fastapi dev src/main.py
curl http://localhost:8000/health
```

### Windows
