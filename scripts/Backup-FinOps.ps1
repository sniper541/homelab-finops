param(
    [Parameter(Mandatory)]
    [string] $Root,
    [string] $RestoreFrom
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
            if ($diagnostic -cmatch '(?m)^FINOPS_RESTORE_PHASE=(read|container|startup|roles|database|checks)\r?$') {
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
        $response = Invoke-BackupSsh "restore $image" @($roleHeader, $database)
        $revision = [Text.Encoding]::ASCII.GetString($response).Trim()
        if ($revision -cnotmatch '^[0-9a-f]{12}$') { throw 'Unexpected restored database revision.' }
        return @{ revision = $revision; restore_seconds = [Math]::Ceiling($timer.Elapsed.TotalSeconds) }
    }
    finally {
        [Array]::Clear($roles)
        [Array]::Clear($database)
        if (Test-Path variable:roleHeader) { [Array]::Clear($roleHeader) }
    }
}

$step = 'open backup destination'
try {
    $backupRoot = Get-Item -LiteralPath $Root
    if (-not $backupRoot.PSIsContainer -or ($backupRoot.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Backup destination must be an existing directory.'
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
    Write-Output "Verified $name. PostgreSQL restore took $($check.restore_seconds) s."
}
catch {
    if (-not $RestoreFrom) {
        try { [void] (Invoke-BackupSsh 'status failure') } catch {}
    }
    # Remote failure details and exception data may contain production material.
    [Console]::Error.WriteLine("FinOps backup failed during: $step.")
    exit 1
}
