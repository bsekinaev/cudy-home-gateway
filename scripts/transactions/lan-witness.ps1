# Transaction mode of lan-check.ps1. The router owns the monotonic deadline.
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$targets = @('https://www.google.com/generate_204', 'https://cp.cloudflare.com/')

function Test-CanonicalIPv4 ($value) {
    $ip = $null
    return ($value -is [string] -and [Net.IPAddress]::TryParse($value, [ref]$ip) -and
        $ip.AddressFamily -eq 'InterNetwork' -and $ip.ToString() -ceq $value -and
        $ip.GetAddressBytes()[0] -notin 0,127 -and $ip.GetAddressBytes()[0] -lt 224)
}

function Get-LanSource ([string]$remote, [string]$hop, [string]$source) {
    # Inspect the ordinary route, including any more-specific VPN route.
    $paths = @(Find-NetRoute -RemoteIPAddress $remote)
    $addresses = @($paths | Where-Object { $_.CimClass.CimClassName -ceq 'MSFT_NetIPAddress' })
    $routes = @($paths | Where-Object { $_.CimClass.CimClassName -ceq 'MSFT_NetRoute' })
    if ($addresses.Count -ne 1 -or $routes.Count -ne 1 -or
        $routes[0].InterfaceIndex -ne $LanInterfaceIndex -or $routes[0].NextHop -cne $hop -or
        $addresses[0].InterfaceIndex -ne $LanInterfaceIndex -or !(Test-CanonicalIPv4 $addresses[0].IPAddress) -or
        $addresses[0].IPAddress -ceq $remote -or ($source -and $addresses[0].IPAddress -cne $source)) {
        throw "The route to $remote does not use the selected LAN path."
    }
    return $addresses[0].IPAddress
}

function Assert-StrongLan {
    $physical = @(Get-NetAdapter -Physical | Where-Object {
        $_.ifIndex -eq $LanInterfaceIndex -and $_.Status -eq 'Up'
    })
    # With weak-host sending another adapter could transmit a socket bound to the LAN IP.
    $weak = @(Get-NetIPInterface -AddressFamily IPv4 | Where-Object {
        $_.InterfaceIndex -ne $LanInterfaceIndex -and $_.ConnectionState -eq 'Connected' -and $_.WeakHostSend -eq 'Enabled'
    })
    if ($physical.Count -ne 1 -or $weak.Count -ne 0) {
        throw 'The witness needs an active physical LAN adapter and strong-host sending on other connected adapters.'
    }
}

function Read-WitnessReply ($lines, [string[]]$fields) {
    if ($lines.Count -ne 1 -or $lines[0].Length -gt 2048) { throw 'Unexpected SSH reply length.' }
    $raw = $lines[0]
    # All public reply fields have scalar ASCII values. Count the original keys before
    # ConvertFrom-Json, which otherwise silently accepts duplicate properties.
    if ($raw -cnotmatch '\A\{[a-zA-Z0-9_" :,\t-]*\}\z' -or
        [regex]::Matches($raw, '"\s*:').Count -ne $fields.Count) {
        throw 'Malformed SSH reply.'
    }
    $reply = ConvertFrom-Json -InputObject $raw
    if ((($reply.PSObject.Properties.Name | Sort-Object) -join ',') -cne (($fields | Sort-Object) -join ',')) {
        throw 'Unexpected SSH reply fields.'
    }
    if (($reply.schema_version -isnot [int] -and $reply.schema_version -isnot [long]) -or
        $reply.schema_version -ne 2 -or $reply.transaction_id -isnot [string] -or
        $reply.transaction_id -cne $TransactionId) { throw 'Invalid transaction identity in SSH reply.' }
    return $reply
}

function Invoke-WitnessSsh ([string]$action, [string]$body) {
    Assert-StrongLan
    $null = Get-LanSource $LanGateway '0.0.0.0' $clientIp
    $command = "gateway main-transaction $action $TransactionId"
    if ($action -ceq 'challenge') {
        $lines = @(& ssh.exe @sshOptions -n "root@$LanGateway" $command)
    } else {
        $lines = @($body | & ssh.exe @sshOptions "root@$LanGateway" $command)
    }
    if ($LASTEXITCODE -ne 0) { throw "The gateway refused or could not complete $action (SSH exit $LASTEXITCODE)." }
    return $lines
}

if ($TransactionId -cnotmatch '\A[a-f0-9]{32}\z' -or !(Test-CanonicalIPv4 $LanGateway)) {
    throw 'A lowercase transaction ID and the literal IPv4 address of the LAN gateway are required.'
}
Assert-StrongLan
$clientIp = Get-LanSource $LanGateway '0.0.0.0'
$sshOptions = @('-4','-T','-F','none','-b',$clientIp,'-p',[string]$SshPort,
    '-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile=~/.ssh/known_hosts','-o','GlobalKnownHostsFile=none',
    '-o','UpdateHostKeys=no','-o','BatchMode=yes','-o','ConnectTimeout=4','-o','ServerAliveInterval=4','-o','ServerAliveCountMax=2')
if ($IdentityFile) {
    $sshOptions += @('-i',(Get-Item -LiteralPath $IdentityFile).FullName,'-o','IdentitiesOnly=yes')
}
$elapsed = [Diagnostics.Stopwatch]::StartNew()
$challenge = Read-WitnessReply @(Invoke-WitnessSsh 'challenge') @('schema_version','phase','transaction_id','boot_id','token','issued_uptime','deadline_uptime')
if ($challenge.phase -isnot [string] -or $challenge.phase -cne 'VERIFYING' -or $challenge.boot_id -isnot [string] -or
    $challenge.boot_id -cnotmatch '\A[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\z' -or
    $challenge.token -isnot [string] -or $challenge.token -cnotmatch '\A[a-f0-9]{32}\z' -or
    $challenge.token -ceq $TransactionId -or
    ($challenge.issued_uptime -isnot [long] -and $challenge.issued_uptime -isnot [int]) -or
    ($challenge.deadline_uptime -isnot [long] -and $challenge.deadline_uptime -isnot [int]) -or
    $challenge.issued_uptime -lt 0 -or $challenge.deadline_uptime -le $challenge.issued_uptime) {
    throw 'The gateway did not return a current verification challenge.'
}

$checks = foreach ($target in $targets) {
    $name = ([uri]$target).Host
    $answers = @(Resolve-DnsName -Name $name -Type A -Server $LanGateway -DnsOnly -NoHostsFile |
        Where-Object { $_.Type -eq 'A' })
    if ($answers.Count -eq 0 -or !(Test-CanonicalIPv4 $answers[0].IPAddress)) {
        throw "No usable IPv4 DNS answer for $name from the LAN gateway."
    }
    $peer = $answers[0].IPAddress
    Assert-StrongLan
    $null = Get-LanSource $peer $LanGateway $clientIp
    $result = @(& curl.exe -q --ipv4 --noproxy '*' --interface $clientIp --resolve ("${name}:443:" + $peer) --connect-timeout 4 --max-time 10 -sS -o NUL -w '%{http_code}|%{remote_ip}|%{local_ip}' $target)
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0 -or $result.Count -ne 1 -or $result[0] -cne "204|$peer|$clientIp") {
        throw "HTTPS verification failed for $name on the selected LAN path."
    }
    $null = Get-LanSource $peer $LanGateway $clientIp
    [pscustomobject]@{Target=$target; HTTP='204'; CurlExit=$exitCode; Passed=$true}
}
if ($elapsed.Elapsed.TotalSeconds -ge ($challenge.deadline_uptime - $challenge.issued_uptime)) {
    throw 'The LAN verification window elapsed.'
}
$receipt = [ordered]@{schema_version=2; transaction_id=$TransactionId; boot_id=$challenge.boot_id; token=$challenge.token; checks=@($checks)}
$reply = Read-WitnessReply @(Invoke-WitnessSsh 'confirm' ($receipt | ConvertTo-Json -Depth 4 -Compress)) @('schema_version','transaction_id','phase')
if ($reply.phase -isnot [string] -or $reply.phase -cne 'COMMITTED') { throw 'The gateway did not acknowledge a committed transaction.' }
$reply | ConvertTo-Json -Compress
