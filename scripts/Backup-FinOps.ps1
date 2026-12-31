param(
    [Parameter(Mandatory)]
    [string] $Root,
    [string] $RestoreFrom,
    [switch] $ApiProbe,
    [switch] $PruneExpired,
    [switch] $CaptureSecrets,
    [string] $CheckSecretsFrom,
    [switch] $MailSecrets,
    [switch] $MailSnapshot
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$remote = '/home/sniper541/homelab-finops/scripts/backup_postgres.sh'
$maxBytes = 128MB
Add-Type -AssemblyName System.Security.Cryptography.ProtectedData

function Invoke-BackupSsh {
    param([string] $Operation, [byte[][]] $InputChunks = @())
    $process = [System.Diagnostics.Process]::new()
    $deadline = [System.Threading.CancellationTokenSource]::new([TimeSpan]::FromMinutes(15))
    $output = [System.IO.MemoryStream]::new()
    $started = $false
    try {
        $process.StartInfo.FileName = (Get-Command ssh.exe -CommandType Application).Source
        $process.StartInfo.Arguments = "-T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 homelab-finops $remote $Operation"
        $process.StartInfo.UseShellExecute = $false
        $process.StartInfo.RedirectStandardInput = $true
        $process.StartInfo.RedirectStandardOutput = $true
        $process.StartInfo.RedirectStandardError = $true
        $started = $process.Start()
        $errors = $process.StandardError.ReadToEndAsync($deadline.Token)

        foreach ($chunk in $InputChunks) {
            [void] $process.StandardInput.BaseStream.WriteAsync($chunk, 0, $chunk.Length, $deadline.Token).GetAwaiter().GetResult()
        }
        $process.StandardInput.Close()

        $buffer = [byte[]]::new(65536)
        $stream = $process.StandardOutput.BaseStream
        while (($length = $stream.ReadAsync($buffer, 0, $buffer.Length, $deadline.Token).GetAwaiter().GetResult()) -gt 0) {
            if ($output.Length + $length -gt $maxBytes) {
                throw 'Backup exceeds the configured in-memory size limit.'
            }
            $output.Write($buffer, 0, $length)
        }
        [void] $process.WaitForExitAsync($deadline.Token).GetAwaiter().GetResult()
        $diagnostic = $errors.GetAwaiter().GetResult()
        if ($process.ExitCode -ne 0) {
            if ($diagnostic -cmatch '(?m)^FINOPS_RESTORE_PHASE=(read|container|startup|roles|database|checks|api)\r?$') {
                [Console]::Error.WriteLine("Isolated restore failed during: $($Matches[1]).")
            }
            if ($Operation.StartsWith('restore ') -and $diagnostic -cmatch '(?m)^psql:[^\r\n]*?ERROR:\s+([0-9A-Z]{5})\s*$') {
                [Console]::Error.WriteLine("Isolated PostgreSQL SQLSTATE: $($Matches[1]).")
            }
            throw "Remote backup command failed: $($Operation.Split(' ')[0])."
        }
        return ,$output.ToArray()
    }
    finally {
        if ($started -and -not $process.HasExited) { $process.Kill($true) }
        $process.Dispose()
        $deadline.Dispose()
        $output.Dispose()
    }
}

function Save-ProtectedBackup {
    param([string] $Path, [byte[]] $Bytes)
    if ($Bytes.Length -eq 0) { throw 'Empty backup payload.' }
    $protected = [System.Security.Cryptography.ProtectedData]::Protect($Bytes, $null, 'CurrentUser')
    [System.IO.File]::WriteAllBytes($Path, $protected)
    $hash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($hash -cne [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($protected))) {
        throw 'Protected backup hash failed after writing.'
    }
    return $hash
}

function Read-ProtectedBackup {
    param([string] $Path, [string] $Hash)
    if ((Get-Item -LiteralPath $Path).Length -gt $maxBytes + 1MB) { throw 'Protected backup is too large.' }
    $protected = [System.IO.File]::ReadAllBytes($Path)
    if ([Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($protected)) -cne $Hash) {
        throw 'Protected backup hash mismatch.'
    }
    return ,([System.Security.Cryptography.ProtectedData]::Unprotect($protected, $null, 'CurrentUser'))
}

function Test-ProtectedConfig {
    param([string] $Directory, $Manifest)
    $config = Read-ProtectedBackup (Join-Path $Directory 'gitops.dpapi') $Manifest.sha256.gitops
    $stream = [IO.MemoryStream]::new($config, $false)
    try {
        $archive = [IO.Compression.ZipArchive]::new($stream, 'Read', $true)
        try {
            foreach ($path in @('applications/backend/deployment.yaml',
                'infrastructure/postgres/statefulset.yaml', 'infrastructure/observability/grafana-values.yaml',
                'infrastructure/observability/dashboards/platform-overview.json')) {
                $entry = $archive.GetEntry($path)
                if (-not $entry -or $entry.Length -eq 0) { throw 'Required GitOps manifest is missing.' }
            }
            foreach ($entry in $archive.Entries) {
                if ($entry.Length -eq 0) { continue }
                $file = $entry.Open()
                try { $file.CopyTo([IO.Stream]::Null) }
                finally { $file.Dispose() }
            }
        }
        finally { $archive.Dispose() }
    }
    finally {
        $stream.Dispose()
        [Array]::Clear($config)
    }

    $grafana = Read-ProtectedBackup (Join-Path $Directory 'grafana.dpapi') $Manifest.sha256.grafana
    try {
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $result = Invoke-BackupSsh 'verify-grafana' @(,$grafana)
        if ([Text.Encoding]::ASCII.GetString($result).Trim() -cne 'grafana-ok') {
            throw 'Unexpected result from Grafana restore.'
        }
        return [Math]::Ceiling($timer.Elapsed.TotalSeconds)
    }
    finally { [Array]::Clear($grafana) }
}

function Test-ProtectedGeneration {
    param([string] $Directory, $Manifest)
    $image = $Manifest.postgres_image
    if ($image -cnotmatch '^docker\.io/library/postgres@sha256:[0-9a-f]{64}$') {
        throw 'Invalid PostgreSQL image in backup metadata.'
    }
    $roles = Read-ProtectedBackup (Join-Path $Directory 'roles.dpapi') $Manifest.sha256.roles
    $database = Read-ProtectedBackup (Join-Path $Directory 'finops.dpapi') $Manifest.sha256.finops
    try {
        $roleHeader = [Text.Encoding]::ASCII.GetBytes([Convert]::ToBase64String($roles) + [char]10)
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $operation = "restore $image"
        if ($ApiProbe) { $operation += ' with-api' }
        $response = Invoke-BackupSsh $operation @($roleHeader, $database)
        $lines = [Text.Encoding]::ASCII.GetString($response).Trim() -split '\r?\n'
        $revision = $lines[0]
        if ($ApiProbe -and ($lines.Count -ne 2 -or $lines[1] -cne 'api-ok')) {
            throw 'Isolated API startup was not verified.'
        }
        if ($revision -cnotmatch '^[0-9a-f]{12}$') { throw 'Unexpected restored database revision.' }
        return @{ revision = $revision; restore_seconds = [Math]::Ceiling($timer.Elapsed.TotalSeconds); api_verified = [bool] $ApiProbe }
    }
    finally {
        [Array]::Clear($roles)
        [Array]::Clear($database)
        if (Test-Path variable:roleHeader) { [Array]::Clear($roleHeader) }
    }
}

function Test-ProtectedSecrets {
    param([string] $Directory, [string] $Operation)
    $hash = (Get-Content -Raw -LiteralPath (Join-Path $Directory 'sha256.txt')).Trim()
    if ($hash -cnotmatch '^[A-F0-9]{64}$') { throw 'Invalid secret archive checksum.' }
    $bytes = Read-ProtectedBackup (Join-Path $Directory 'secrets.dpapi') $hash
    try {
        $result = Invoke-BackupSsh $Operation @(,$bytes)
        if ([Text.Encoding]::ASCII.GetString($result).Trim() -cne 'secrets-ok') {
            throw 'Isolated secret import failed.'
        }
    }
    finally { [Array]::Clear($bytes) }
}

function Remove-ExpiredGenerations {
    param([string] $Directory)
    $files = @('roles.dpapi', 'finops.dpapi', 'gitops.dpapi', 'grafana.dpapi', 'manifest.json')
    $complete = Get-ChildItem -LiteralPath $Directory -Directory | Where-Object {
        $_.Name -cmatch '^stage28-[0-9]{8}T[0-9]{9}Z$' -and
            -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint)
    } | ForEach-Object {
        $contents = @(Get-ChildItem -LiteralPath $_.FullName -Force)
        if ($contents.Count -ne $files.Count -or @($contents | Where-Object {
            $_.PSIsContainer -or ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $_.Name -cnotin $files
        }).Count) { return }
        try {
            $manifest = Get-Content -Raw -LiteralPath (Join-Path $_.FullName 'manifest.json') | ConvertFrom-Json -AsHashtable
            if (-not ($manifest.verified_utc -and $manifest.verification.revision -and
                      $manifest.verification.grafana_restore_seconds)) { return }
            foreach ($archive in @('roles', 'finops', 'gitops', 'grafana')) {
                $actual = (Get-FileHash -LiteralPath (Join-Path $_.FullName "$archive.dpapi") -Algorithm SHA256).Hash
                if ($actual -cne $manifest.sha256[$archive]) { return }
            }
            $_
        }
        catch { return }
    } | Sort-Object Name -Descending

    foreach ($generation in ($complete | Select-Object -Skip 14)) {
        $time = [DateTimeOffset]::ParseExact($generation.Name, "'stage28-'yyyyMMdd'T'HHmmssfff'Z'",
            [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal)
        if ($time -ge [DateTimeOffset]::UtcNow.AddDays(-14)) { continue }
        foreach ($file in $files) {
            Remove-Item -LiteralPath (Join-Path $generation.FullName $file)
        }
        [IO.Directory]::Delete($generation.FullName, $false)
    }
}

$step = 'open backup destination'
try {
    $backupRoot = Get-Item -LiteralPath $Root
    if (-not $backupRoot.PSIsContainer -or ($backupRoot.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Backup destination must be an existing directory.'
    }
    if (($CaptureSecrets -or $CheckSecretsFrom) -and ($RestoreFrom -or $ApiProbe -or $PruneExpired -or
            ($CaptureSecrets -and $CheckSecretsFrom))) {
        throw 'Secret backup modes must be used separately from data backup and retention.'
    }
    if ($MailSecrets -and -not ($CaptureSecrets -or $CheckSecretsFrom)) {
        throw 'MailSecrets requires a secret capture or check operation.'
    }
    if ($MailSnapshot) {
        if ($RestoreFrom -or $ApiProbe -or $PruneExpired -or $CaptureSecrets -or $CheckSecretsFrom) {
            throw 'MailSnapshot requires a separate backup run.'
        }
        $step = 'capture and encrypt Stalwart snapshot'
        $name = [DateTimeOffset]::UtcNow.ToString("'mail-'yyyyMMdd'T'HHmmssfff'Z'")
        $directory = Join-Path $backupRoot.FullName "$name.partial"
        [void] (New-Item -Path $directory -ItemType Directory)
        $path = Join-Path $directory 'rocksdb.dpapi'
        $snapshot = Invoke-BackupSsh 'mail-snapshot'
        try {
            $hash = Save-ProtectedBackup $path $snapshot
            Set-Content -LiteralPath (Join-Path $directory 'sha256.txt') -Value $hash
            $step = 'verify saved Stalwart snapshot'
            $saved = Read-ProtectedBackup $path $hash
            try {
                if ([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($saved)) -cne
                    [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($snapshot))) {
                    throw 'Saved snapshot did not match the Stalwart archive.'
                }
            }
            finally { [Array]::Clear($saved) }
        }
        finally { [Array]::Clear($snapshot) }
        $step = 'publish verified Stalwart snapshot'
        [System.IO.Directory]::Move($directory, (Join-Path $backupRoot.FullName $name))
        Write-Output "Verified $name."
        exit 0
    }
    $secretOperation = if ($MailSecrets) { 'mail-secrets' } else { 'secrets' }
    if ($CheckSecretsFrom) {
        $step = 'verify saved secrets'
        Test-ProtectedSecrets (Get-Item -LiteralPath $CheckSecretsFrom).FullName "verify-$secretOperation"
        Write-Output 'Verified secret archive import in isolation.'
        exit 0
    }
    if ($CaptureSecrets) {
        $step = 'collect and encrypt allowed secrets'
        $name = "$secretOperation-$([DateTimeOffset]::UtcNow.ToString("yyyyMMdd'T'HHmmssfff'Z'"))"
        $directory = Join-Path $backupRoot.FullName "$name.partial"
        [void] (New-Item -Path $directory -ItemType Directory)
        $secrets = Invoke-BackupSsh $secretOperation
        try {
            $hash = Save-ProtectedBackup (Join-Path $directory 'secrets.dpapi') $secrets
            Set-Content -LiteralPath (Join-Path $directory 'sha256.txt') -Value $hash
        }
        finally { [Array]::Clear($secrets) }
        $step = 'verify isolated secret import'
        Test-ProtectedSecrets $directory "verify-$secretOperation"
        $step = 'publish verified secret archive'
        [System.IO.Directory]::Move($directory, (Join-Path $backupRoot.FullName $name))
        Write-Output "Verified $name."
        exit 0
    }
    if ($RestoreFrom) {
        $step = 'verify saved generation'
        $directory = (Get-Item -LiteralPath $RestoreFrom).FullName
        $manifest = Get-Content -Raw -LiteralPath (Join-Path $directory 'manifest.json') | ConvertFrom-Json
        $check = Test-ProtectedGeneration $directory $manifest
        if ($manifest.sha256.PSObject.Properties['grafana']) {
            $check.grafana_restore_seconds = Test-ProtectedConfig $directory $manifest
        }
        $check | ConvertTo-Json -Compress
        exit 0
    }

    $step = 'create generation'
    $started = [DateTimeOffset]::UtcNow
    $name = $started.ToString("'stage28-'yyyyMMdd'T'HHmmssfff'Z'")
    $directory = Join-Path $backupRoot.FullName "$name.partial"
    [void] [System.IO.Directory]::CreateDirectory($directory)

    $step = 'collect and encrypt PostgreSQL'
    $image = [Text.Encoding]::ASCII.GetString((Invoke-BackupSsh image)).Trim()
    if ($image -cnotmatch '^docker\.io/library/postgres@sha256:[0-9a-f]{64}$') { throw 'Unexpected PostgreSQL image.' }
    $roles = Invoke-BackupSsh roles
    try {
        $roleHash = Save-ProtectedBackup (Join-Path $directory 'roles.dpapi') $roles
    }
    finally { [Array]::Clear($roles) }
    $snapshot = [DateTimeOffset]::UtcNow
    $database = Invoke-BackupSsh database
    try {
        $dataHash = Save-ProtectedBackup (Join-Path $directory 'finops.dpapi') $database
    }
    finally { [Array]::Clear($database) }
    $step = 'collect and encrypt GitOps and Grafana'
    $gitops = Invoke-BackupSsh config
    try { $gitHash = Save-ProtectedBackup (Join-Path $directory 'gitops.dpapi') $gitops }
    finally { [Array]::Clear($gitops) }
    $grafana = Invoke-BackupSsh grafana
    try { $grafanaHash = Save-ProtectedBackup (Join-Path $directory 'grafana.dpapi') $grafana }
    finally { [Array]::Clear($grafana) }
    $manifest = @{
        postgres_image = $image
        snapshot_not_before_utc = $snapshot.ToString('o')
        sha256 = @{ roles = $roleHash; finops = $dataHash; gitops = $gitHash; grafana = $grafanaHash }
    }

    Set-Content -LiteralPath (Join-Path $directory 'manifest.json') -Value ($manifest | ConvertTo-Json -Depth 4)
    $step = 'restore PostgreSQL'
    $check = Test-ProtectedGeneration $directory ([pscustomobject] $manifest)
    $step = 'verify GitOps and restore Grafana'
    $check.grafana_restore_seconds = Test-ProtectedConfig $directory ([pscustomobject] $manifest)
    $manifest.verification = $check
    $manifest.verified_utc = [DateTimeOffset]::UtcNow.ToString('o')
    Set-Content -LiteralPath (Join-Path $directory 'manifest.json') -Value ($manifest | ConvertTo-Json -Depth 4)
    $step = 'publish verified generation'
    [System.IO.Directory]::Move($directory, (Join-Path $backupRoot.FullName $name))
    $step = 'record successful check'
    [void] (Invoke-BackupSsh 'status success')
    if ($PruneExpired) {
        $step = 'apply retention'
        Remove-ExpiredGenerations $backupRoot.FullName
    }
    Write-Output "Verified $name. PostgreSQL restore took $($check.restore_seconds) s."
}
catch {
    if (-not ($RestoreFrom -or $CaptureSecrets -or $CheckSecretsFrom -or $MailSnapshot)) {
        try { [void] (Invoke-BackupSsh 'status failure') } catch {}
    }
    # Remote failure details and exception data may contain production material.
    [Console]::Error.WriteLine("FinOps backup failed during: $step.")
    exit 1
}
