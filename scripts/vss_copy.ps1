# 用 VSS 卷影副本复制微信 WebView 的 Cookies 与 Local State（需管理员）
# 用 [System.IO.File] 访问 \\?\GLOBALROOT 路径（PowerShell 的 Test-Path/Copy-Item 不支持）
$ErrorActionPreference = 'Continue'
$src = 'C:\Users\Administrator\AppData\Roaming\Tencent\xwechat\radium\web\profiles'
$dst = Join-Path $env:TEMP 'wx_vss_copy'
try {
    if (Test-Path $dst) { Remove-Item $dst -Recurse -Force | Out-Null }
    New-Item -ItemType Directory -Path $dst | Out-Null
} catch {
    Write-Output "DST_FAILED:$($_.Exception.Message)"
    exit 1
}

$r = (Get-WmiObject -List Win32_ShadowCopy).Create('C:\', 'ClientAccessible')
if ($r.ReturnValue -ne 0) {
    Write-Output "VSS_FAILED:$($r.ReturnValue)"
    exit 1
}
$id = $r.ShadowID
$shadow = Get-WmiObject Win32_ShadowCopy | Where-Object { $_.ID -eq $id }
$dev = $shadow.DeviceObject.Trim()
Write-Output "DEVICE:$dev"

$webRel = "Users\Administrator\AppData\Roaming\Tencent\xwechat\radium\web\Local State"
$webState = "$dev\$webRel"
try {
    if ([System.IO.File]::Exists($webState)) {
        [System.IO.File]::Copy($webState, (Join-Path $dst 'Local State'), $true)
        Write-Output "COPIED_STATE"
    } else {
        Write-Output "NO_STATE"
    }
} catch {
    Write-Output "STATE_FAILED:$($_.Exception.Message)"
}

try {
    Get-ChildItem $src -Directory | ForEach-Object {
        $name = $_.Name
        $rel = "Users\Administrator\AppData\Roaming\Tencent\xwechat\radium\web\profiles\$name"
        $cookies = "$dev\$rel\Network\Cookies"
        $exists = $false
        try { $exists = [System.IO.File]::Exists($cookies) } catch { $exists = $false }
        if ($exists) {
            $target = Join-Path $dst $name
            New-Item -ItemType Directory -Path $target -Force | Out-Null
            try {
                [System.IO.File]::Copy($cookies, (Join-Path $target 'Cookies'), $true)
                $state = "$dev\$rel\Local State"
                if ([System.IO.File]::Exists($state)) {
                    [System.IO.File]::Copy($state, (Join-Path $target 'Local State'), $true)
                }
                Write-Output "COPIED:$name"
            } catch {
                Write-Output "COPY_FAILED:$name $($_.Exception.Message)"
            }
        } else {
            Write-Output "NO_COOKIES:$name"
        }
    }
} catch {
    Write-Output "LOOP_FAILED:$($_.Exception.Message)"
} finally {
    try { $shadow.Delete() | Out-Null } catch { }
    Write-Output "DONE:$dst"
}
