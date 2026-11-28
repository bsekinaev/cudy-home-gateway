# Offline end-to-end contract. All Windows networking commands are replaced here.
$ErrorActionPreference = 'Stop'
$runner = Join-Path (Split-Path $PSScriptRoot) 'lan-check.ps1'
$testId = 'a' * 32
$testBoot = '15fc219d-c09b-4f7b-a7e8-7e36eb756c59'
$testToken = 'b' * 32
$testGateway = '192.0.2.1'
$testSource = '192.0.2.2'
$testUrls = @('https://www.google.com/generate_204', 'https://cp.cloudflare.com/')
$testPeers = @('198.51.100.8', '203.0.113.9')
$fixture = @{}

function Assert-True ($condition, $reason) {
    if (!$condition) { throw $reason }
}
function Get-NetAdapter {
    Assert-True ($args -contains '-Physical') 'Did not require a physical adapter'
    if ($fixture.case -ne 'virtual-adapter') {
        [pscustomobject]@{ifIndex=8; Status='Up'}
    }
}
function Get-NetIPInterface {
    if ($fixture.case -eq 'weak-host') {
        [pscustomobject]@{InterfaceIndex=97; WeakHostSend='Enabled'; ConnectionState='Connected'}
    }
}
function Find-NetRoute ($RemoteIPAddress, $LocalIPAddress) {
    $hop = if ($RemoteIPAddress -eq $testGateway) { '0.0.0.0' } else { $testGateway }
    $index = 8
    if ($RemoteIPAddress -eq $testGateway -and $fixture.case -eq 'ssh-on-vpn') { $index = 97 }
    if ($RemoteIPAddress -eq $testPeers[1]) {
        if ($fixture.case -eq 'vpn-split-route') { $index = 97 }
        if ($fixture.case -eq 'wrong-gateway' -or
            ($fixture.case -eq 'route-changed' -and $fixture.probes -eq 2)) { $hop = '192.0.2.99' }
    }
    [pscustomobject]@{CimClass=@{CimClassName='MSFT_NetIPAddress'}; InterfaceIndex=$index; IPAddress=$testSource}
    [pscustomobject]@{CimClass=@{CimClassName='MSFT_NetRoute'}; InterfaceIndex=$index; NextHop=$hop}
}
function Resolve-DnsName ($Name, $Type, $Server, [switch]$DnsOnly, [switch]$NoHostsFile) {
    Assert-True ($Type -eq 'A' -and $Server -ceq $testGateway -and $DnsOnly -and $NoHostsFile) 'DNS did not use the LAN router'
    $index = @('www.google.com','cp.cloudflare.com').IndexOf($Name)
    Assert-True ($index -ge 0) 'Unexpected DNS name'
    [pscustomobject]@{Type='A'; IPAddress=$testPeers[$index]}
}
function curl.exe {
    $index = $testUrls.IndexOf($args[-1])
    Assert-True ($index -ge 0 -and $args[0] -ceq '-q' -and
        $args[$args.IndexOf('--noproxy') + 1] -ceq '*') 'Unexpected target, proxy, or curl configuration'
    $fixture.probes++
    $global:LASTEXITCODE = 0
    if ($fixture.case -eq 'standalone') { return '204' }
    $hostName = ([uri]$testUrls[$index]).Host
    Assert-True ($args -contains '--interface' -and $args[$args.IndexOf('--interface') + 1] -ceq $testSource -and
        $args -contains '--resolve' -and $args[$args.IndexOf('--resolve') + 1] -ceq ("${hostName}:443:" + $testPeers[$index])) 'Curl socket is not pinned'
    $http = '204'
    $peer = $testPeers[$index]
    $source = $testSource
    if ($fixture.case -eq 'wrong-peer') { $peer = '203.0.113.45' }
    if ($fixture.case -eq 'wrong-source') { $source = '198.51.100.45' }
    if ($fixture.case -eq 'http-redirect') { $http = '302' }
    if ($fixture.case -eq 'curl-error') { $global:LASTEXITCODE = 60 }
    return "$http|$peer|$source"
}
function ssh.exe {
    Assert-True ($args -contains "root@$testGateway" -and $args -contains 'StrictHostKeyChecking=yes' -and
        $args -contains 'BatchMode=yes' -and $args -contains 'UserKnownHostsFile=~/.ssh/known_hosts' -and
        $args -contains 'GlobalKnownHostsFile=none' -and $args[$args.IndexOf('-F') + 1] -ceq 'none' -and
        $args[$args.IndexOf('-b') + 1] -ceq $testSource) 'SSH binding or host key validation missing'
    $global:LASTEXITCODE = 0
    $body = @($input)
    if ($args[-1] -ceq "gateway main-transaction challenge $testId") {
        Assert-True ($body.Count -eq 0) 'Unexpected challenge input'
        $fixture.challenges++
        $reply = [ordered]@{schema_version=2; transaction_id=$testId; phase='VERIFYING'; boot_id=$testBoot
            token=$testToken; issued_uptime=10; deadline_uptime=90}
        switch ($fixture.case) {
            'version-type' { $reply.schema_version = '2' }
            'wrong-id' { $reply.transaction_id = 'c' * 32 }
            'wrong-phase' { $reply.phase = 'PREPARED' }
            'phase-type' { $reply.phase = $true }
            'id-as-token' { $reply.token = $testId }
            'bad-boot' { $reply.boot_id = 'not-a-boot-id' }
            'expired' { $reply.deadline_uptime = 10 }
            'uptime-type' { $reply.issued_uptime = '10' }
            'extra-field' { $reply.extra = 'unexpected' }
            'ssh-error' { $global:LASTEXITCODE = 255 }
        }
        $replyJson = $reply | ConvertTo-Json -Compress
        if ($fixture.case -eq 'dup-field') { $replyJson = $replyJson.Replace('{"schema_version"', '{"schema_version":2,"schema_version"') }
        return $replyJson
    }
    Assert-True ($args[-1] -ceq "gateway main-transaction confirm $testId") 'Unexpected SSH command'
    $fixture.confirms++
    Assert-True ($fixture.probes -eq 2 -and $body.Count -eq 1) 'Confirmation omitted one of the probes or the receipt'
    $fixture.receipt = $body[0] | ConvertFrom-Json
    if ($fixture.case -eq 'confirm-refused') { $global:LASTEXITCODE = 75 }
    $phase = switch ($fixture.case) {
        'wrong-ack' { 'VERIFYING' }
        'ack-type' { $true }
        default { 'COMMITTED' }
    }
    return (@{schema_version=2;transaction_id=$testId;phase=$phase} | ConvertTo-Json -Compress)
}

function Invoke-Case ($name) {
    $fixture.Clear()
    $fixture.case = $name
    $fixture.challenges = $fixture.confirms = $fixture.probes = 0
    $arguments = @{TransactionId=$testId; LanInterfaceIndex=8; LanGateway=$testGateway}
    $errorMessage = $null
    try { $output = & $runner @arguments } catch { $errorMessage = $_.Exception.Message }
    if ($name -eq 'success') {
        Assert-True ($null -eq $errorMessage) "Valid witness rejected: $errorMessage"
        Assert-True (($output | ConvertFrom-Json).phase -ceq 'COMMITTED') 'Missing final acknowledgment'
        $receipt = $fixture.receipt
        Assert-True ($receipt.schema_version -isnot [string] -and $receipt.schema_version -eq 2 -and
            $receipt.boot_id -ceq $testBoot -and $receipt.transaction_id -ceq $testId -and $receipt.token -ceq $testToken -and
            @($receipt.PSObject.Properties).Count -eq 5 -and $receipt.checks.Count -eq 2) 'Incorrect receipt identity'
        for ($i=0; $i -lt 2; $i++) {
            $row = $receipt.checks[$i]
            Assert-True ($row.Target -ceq $testUrls[$i] -and $row.HTTP -is [string] -and $row.HTTP -ceq '204' -and
                $row.Passed -is [bool] -and $row.Passed -and $row.CurlExit -isnot [string] -and $row.CurlExit -eq 0 -and
                @($row.PSObject.Properties).Count -eq 4) 'Incorrect receipt evidence'
        }
    } else {
        Assert-True ($null -ne $errorMessage) "$name did not fail closed"
    }
    $expected = [int]($name -in 'success','confirm-refused','wrong-ack','ack-type')
    Assert-True ($fixture.confirms -eq $expected) "$name sent an unexpected confirmation"
}

$cases = @('success','virtual-adapter','weak-host','ssh-on-vpn','vpn-split-route','wrong-gateway','route-changed',
    'wrong-peer','wrong-source','http-redirect','curl-error','version-type','wrong-id','wrong-phase','phase-type','id-as-token',
    'bad-boot','expired','uptime-type','extra-field','dup-field','ssh-error','confirm-refused','wrong-ack','ack-type')
foreach ($name in $cases) { Invoke-Case $name }
$fixture.case = 'standalone'
$standalone = @(& $runner)
Assert-True ($standalone.Count -eq 2 -and ($standalone[0] | ConvertFrom-Json).Passed) 'Standalone probes regressed'
$legacy = & $runner -OperationToken $testToken | ConvertFrom-Json
Assert-True ($legacy.schema_version -eq 1 -and $legacy.token -ceq $testToken -and $legacy.checks.Count -eq 2) 'Legacy receipt regressed'
Write-Output ("Passed {0} LAN witness scenarios." -f ($cases.Count + 2))
