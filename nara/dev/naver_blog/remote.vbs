' Wonpick promo remote runner: runs remote.ps1 without a window (Task Scheduler, every 30 min)
Dim sh, dir
Set sh = CreateObject("WScript.Shell")
dir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & dir & "\remote.ps1""", 0, True
