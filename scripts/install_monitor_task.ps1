# 安装公众号更新监测计划任务（需以管理员身份运行 PowerShell）
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\install_monitor_task.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\install_monitor_task.ps1 -Minutes 60
#
# 卸载：
#   Unregister-ScheduledTask -TaskName "JZYH-News-Monitor" -Confirm:$false

param(
    [string]$Root = "C:\Users\Administrator\Desktop\晋城职业技术学院知识库",
    [string]$Project = "C:\Users\Administrator\Desktop\公众号",
    [int]$Minutes = 30
)

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) {
    Write-Error "未找到 python，请先安装 Python 并加入 PATH。"
    exit 1
}

$argument = "-m backend.app.monitor --root `"$Root`""
$action = New-ScheduledTaskAction -Execute $python -Argument $argument -WorkingDirectory $Project
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minutes) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd

Register-ScheduledTask `
    -TaskName "JZYH-News-Monitor" `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "每 $Minutes 分钟监测快捷列表公众号，新文章自动下载并同步数据库" `
    -Force | Out-Null

Write-Host "已创建计划任务 JZYH-News-Monitor，每 $Minutes 分钟运行。"
Write-Host "任务命令：$python $argument"
Write-Host "日志：$Root\monitor.log"
