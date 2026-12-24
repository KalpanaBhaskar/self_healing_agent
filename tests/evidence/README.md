# Evidence adapter tests

Install the project and adapter dependencies, then run:

```powershell
python -m pip install -r requirements.txt -r adapters/requirements.txt
python -m unittest discover -s tests/evidence -v
```

The local proxy test never forwards requests. It points a test request at a
local HTTP proxy that returns a rate limit or delays until the client times
out.

The permission and live-versus-bundle test also needs `EVIDENCE_TEST_DATABASE_URL`
to point to a disposable PostgreSQL database whose name contains `test`. The
test creates a uniquely named schema and loader role, revokes the role's insert
permission, and removes both after the test. It skips when the variable is not
set.
