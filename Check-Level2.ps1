# Offline tests use a disposable database with no published ports or external network.
$ErrorActionPreference='Stop'
Push-Location $PSScriptRoot
$db = 'review-test-' + [guid]::NewGuid().ToString('N')
$started = $false
try {
    python -B -m unittest discover -s tests -p test_git_repository.py
    if ($LASTEXITCODE) { throw 'Host Git tests failed' }
    docker build -q -t self-healing-validation .
    if ($LASTEXITCODE) { throw 'Validation image build failed' }
    $password = [guid]::NewGuid().ToString('N')
    docker run --rm -d --name $db --network none --tmpfs /var/lib/postgresql/data -e POSTGRES_DB=review_test -e "POSTGRES_PASSWORD=$password" postgres:16-alpine
    if ($LASTEXITCODE) { throw 'Test database startup failed' }
    $started=$true
    for ($i=0; $i -lt 30; $i++) {
        docker exec $db pg_isready -q -h 127.0.0.1 -U postgres -d review_test
        if (!$LASTEXITCODE) { break }
        Start-Sleep -Seconds 1
    }
    if ($LASTEXITCODE) { throw 'Test database unavailable' }
    $dsn = "postgresql://postgres:$password@127.0.0.1/review_test"
    docker run --rm --network "container:$db" -e "EVIDENCE_TEST_DATABASE_URL=$dsn" --entrypoint python self-healing-validation -B -m pytest -q -p no:cacheprovider tests --ignore=tests/test_git_repository.py -rs --tb=short
    if ($LASTEXITCODE) { throw 'Offline validation failed' }
} finally {
    if ($started) { docker stop -t 3 $db | Out-Null }
    Pop-Location
}
