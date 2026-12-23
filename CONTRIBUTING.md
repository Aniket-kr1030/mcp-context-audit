# Contributing

Run the tests before opening a pull request:

```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests
```

New config shapes are especially welcome. Add a fixture and a parser test.
Please do not commit real tokens or personal config files; redact env values.
