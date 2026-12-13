param(
    [string]$WorkerName = 'chito-project-serverless-dev'
)

$ErrorActionPreference = 'Stop'

if ($WorkerName -notmatch '^[a-z0-9][a-z0-9-]{0,62}$') {
    throw 'Worker name contains unsupported characters.'
}

$appDirectory = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location -LiteralPath $appDirectory
try {
    $ownerId = Read-Host 'Owner Telegram ID (digits only)'
    $cardSecure = Read-Host 'Manual payment card number' -AsSecureString
    $holderSecure = Read-Host 'Manual payment account-holder name' -AsSecureString

    $ownerId = $ownerId.Trim()
    if ($ownerId -notmatch '^[1-9][0-9]{0,14}$') {
        throw 'Owner Telegram ID must contain 1 to 15 digits.'
    }

    $cardPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($cardSecure)
    $holderPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($holderSecure)
    try {
        $cardNumber = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($cardPointer) -replace '[ -]', ''
        $accountHolder = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($holderPointer).Trim()
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($cardPointer)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($holderPointer)
    }

    if ($cardNumber -notmatch '^[0-9]{16}$') {
        throw 'Card number must contain exactly 16 digits after spaces and hyphens are removed.'
    }
    if ($accountHolder.Length -lt 2 -or $accountHolder.Length -gt 160 -or $accountHolder -match '[\x00-\x1F\x7F]') {
        throw 'Account-holder name must be 2 to 160 printable characters.'
    }

    function Set-WorkerSecretFromMemory {
        param(
            [Parameter(Mandatory = $true)][ValidateSet('OWNER_TELEGRAM_ID', 'MANUAL_PAYMENT_CARD', 'MANUAL_PAYMENT_HOLDER')][string]$Name,
            [Parameter(Mandatory = $true)][string]$Value
        )

        $processInfo = [Diagnostics.ProcessStartInfo]::new()
        $processInfo.FileName = $env:ComSpec
        $processInfo.Arguments = "/d /s /c `"npx.cmd wrangler secret put $Name --name $WorkerName`""
        $processInfo.WorkingDirectory = $appDirectory
        $processInfo.UseShellExecute = $false
        $processInfo.CreateNoWindow = $true
        $processInfo.RedirectStandardInput = $true
        $processInfo.RedirectStandardOutput = $true
        $processInfo.RedirectStandardError = $true
        $processInfo.StandardInputEncoding = [Text.UTF8Encoding]::new($false)
        $processInfo.StandardOutputEncoding = [Text.UTF8Encoding]::new($false)
        $processInfo.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)

        $process = [Diagnostics.Process]::new()
        $process.StartInfo = $processInfo
        if (-not $process.Start()) {
            throw "Could not start Wrangler for $Name."
        }
        $process.StandardInput.WriteLine($Value)
        $process.StandardInput.Close()
        $stdout = $process.StandardOutput.ReadToEnd()
        $stderr = $process.StandardError.ReadToEnd()
        $process.WaitForExit()

        # Never echo a value even if a future CLI version includes stdin in an error.
        $safeOutput = ($stdout + $stderr).Replace($Value, '[redacted]')
        if ($process.ExitCode -ne 0) {
            if ($safeOutput) { Write-Host $safeOutput.Trim() }
            throw "Wrangler failed while setting $Name (exit $($process.ExitCode))."
        }
        Write-Host "Stored Worker Secret: $Name"
        Remove-Variable stdout, stderr, safeOutput -ErrorAction SilentlyContinue
    }

    Set-WorkerSecretFromMemory -Name 'OWNER_TELEGRAM_ID' -Value $ownerId
    Set-WorkerSecretFromMemory -Name 'MANUAL_PAYMENT_CARD' -Value $cardNumber
    Set-WorkerSecretFromMemory -Name 'MANUAL_PAYMENT_HOLDER' -Value $accountHolder

    Remove-Variable ownerId, cardNumber, accountHolder -ErrorAction SilentlyContinue
    Write-Host 'Provisioning complete. The Worker stays disabled until application parity and cutover checks pass.'
}
finally {
    Pop-Location
}
