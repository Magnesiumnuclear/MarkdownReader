<#
.SYNOPSIS
    備份設定檔。
.PARAMETER Path
    要備份的資料夾，例如 C:\Users & D:\資料 #1。
.Notes  #不是結尾
#>
# .SYNOPSIS 單行寫法
#
## .Example 前面隔了一行
  # .SYNOPSIS 有縮排就只是註解
#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position=0)]
    [ValidateSet('全部', 'it''s', "雙")] [string[]] $Path,
    [System.Collections.Generic.List[int]]$Ids = @(1, 2),
    [switch]$Force # 尾端註解
)

function global:Copy-Config {
    process {
        ForEach-Object { $_.Name -replace '\.md$', "`t新`"名`"字" }
        Get-ChildItem -Path $env:APPDATA -Filter *.md | Where-Object { $_.Length -gt 10KB -and -not $script:skip }
        foreach ($f in $files) { if ($f -is [string]) { continue } else { return $null } }
    }
}

cd C:\temp; ls
LS -Recurse | sort Length | select -First 3
type.exe a.txt
echo.
$x = "共 $($items.Count) 個 $name，$(if ($a) { "巢狀 $(Get-Date -Format 'yyyy')" } else { ")" }) 完""成"
$y = 'a' + "" + ''
$here = @"
第一行 $name "引號" $(Get-Item 'x')
  "@ 有縮排，不是結尾
"@
$single = @'
$name 'x' "y" $(不算)
 '@
'@
Invoke-WebRequest @args; Some-Tool --flag -f -File x -eq2
`$escaped `" `n $local:v ${a b} $? $$ @@home
[int] [string] x [Math]::Max(1,2) $a[0] [0] [未知型別] [a
<b> -5 - 3 % 2 | ? { 名稱-一 }
try { throw "x`0y`q" } catch [IOException], [Exception] { } finally { }
.\script.ps1 -Verbose:$false
Get-5 Set-設定 -路徑 x -5if
