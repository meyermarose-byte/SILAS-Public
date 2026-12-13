param(
    [Parameter(Mandatory=$true)]
    [string]$Address
)
$ErrorActionPreference = 'Stop'
try {
    if ($Address -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' -or
        [System.Net.IPAddress]::Parse($Address).AddressFamily -ne 'InterNetwork') {
        throw 'Enter a valid private IPv4 address in SILAS.'
    }
    $name = 'SILAS-Mobile-8443'
    $rule = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
    $scope = @{
        Name = $name
        Profile = 'Private'
        Direction = 'Inbound'
        Action = 'Allow'
        Enabled = 'True'
        Protocol = 'TCP'
        LocalPort = 8443
        LocalAddress = $Address
        RemoteAddress = 'LocalSubnet'
    }
    if ($rule) {
        Set-NetFirewallRule @scope
    } else {
        New-NetFirewallRule @scope -DisplayName 'SILAS mobile (home Wi-Fi)' | Out-Null
    }
    Write-Host "SILAS mobile access enabled on the Windows Private network at ${Address}:8443."
} catch {
    Write-Host $_.Exception.Message
} finally {
    Read-Host 'Press Enter to close' | Out-Null
}
