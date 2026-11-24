# 安装每日增量同步计划任务（需以管理员身份运行 PowerShell）
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\install_sync_task.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\install_sync_task.ps1 -At "08:30"
#
# 卸载：
#   Unregister-ScheduledTask -TaskName "JZYH-News-Sync" -Confirm:$false

param(
    [string]$Root = "C:\Users\Administrator\Desktop\晋城职业技术学院知识库",
    [string]$Project = "C:\Users\Administrator\Desktop\公众号",
    [string]$At = "09:00"
)

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) {
    Write-Error "未找到 python，请先安装 Python 并加入 PATH。"
    exit 1
}

$argument = "-m backend.app.tools sync --root `"$Root`" --apply"
$action = New-ScheduledTaskAction -Execute $python -Argument $argument -WorkingDirectory $Project
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd

Register-ScheduledTask `
    -TaskName "JZYH-News-Sync" `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "每天增量同步公众号文章到 jzyh.toolbox_news" `
    -Force | Out-Null

Write-Host "已创建计划任务 JZYH-News-Sync，每天 $At 运行。"
Write-Host "任务命令：$python $argument"
